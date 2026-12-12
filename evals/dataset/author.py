"""Write the eval tenders: evals/dataset/tenders/T01.yaml ... T30.yaml, and their PDFs.

    make eval-dataset        (uv run python -m evals.dataset.author)

Each tender is a short spec below (what it requires, how it's laid out, what
trap it sets). This script turns a spec into full tender text, using several
phrasings per clause type and several ways of writing amounts, so no two
tenders read alike. It records the answers as it writes the text, so a
label's quote and page are exact by construction. Expected verdicts come from
evals/oracle.py.

The YAML is the dataset; this script is how it was made. Re-running it
rewrites the YAML from the specs (deterministically: wording choices are
seeded by tender id), so edit the specs, not the YAML. Everything here is
synthetic: no real tender, buyer or company.

Traps covered (see each spec's `tests`): corrigenda that change, add or don't
change criteria (one scanned); criteria in tables, in an annexure, on a
scanned page, deep in a long document; contradictions between the main
tender and an annexure; amounts in words, in crore with decimals, with
Indian digit grouping; turnover over five years; optional criteria;
distractor amounts (EMD, estimated cost, BoQ prices); high-risk clauses;
work outside the companies' field.
"""

# ruff: noqa: E501
# (The tender specs below are data; their clause text reads better unwrapped.)

import random
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

import yaml

from db.models.enums import CompanyDocType
from db.models.enums import CompanyDocType as D
from evals.oracle import expected_verdict
from evals.render import render_tender
from evals.schema import (
    COMPANY_KEYS,
    DATASET,
    Block,
    DocKind,
    ExpectedRequirement,
    Page,
    ReqKind,
    TenderDocument,
    TenderLabel,
    load_companies,
)

L = 100_000
CR = 10_000_000

# --- amounts ------------------------------------------------------------------------

_ONES = [
    "Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten",
    "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen",
    "Eighteen", "Nineteen",
]  # fmt: skip
_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]


def _words(n: int) -> str:
    if n < 20:
        return _ONES[n]
    return _TENS[n // 10] + ("" if n % 10 == 0 else f" {_ONES[n % 10]}")


def in_words(amount: int) -> str:
    """Rupees in Indian words, for whole lakhs: 12500000 -> 'One Crore Twenty Five Lakh'."""
    crore, lakh = divmod(amount // L, 100)
    parts = []
    if crore:
        parts.append(f"{_words(crore)} Crore")
    if lakh:
        parts.append(f"{_words(lakh)} Lakh")
    return " ".join(parts)


def indian_digits(amount: int) -> str:
    """12500000 -> '1,25,00,000' (Indian grouping: 3 digits, then 2s)."""
    s = str(amount)
    head, tail = s[:-3], s[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join([*groups, tail])


AmountStyle = Literal["lakh", "digits", "crore", "words"]


def money(amount: int, style: AmountStyle) -> str:
    if style == "digits":
        return f"Rs. {indian_digits(amount)}/-"
    if style == "crore":
        return f"INR {amount / CR:.2f} Crore"
    if style == "words":
        return f"Rs. {indian_digits(amount)}/- (Rupees {in_words(amount)} only)"
    if amount >= CR and amount % CR == 0:
        return f"Rs. {amount // CR} Crore"
    if amount >= CR:
        return f"Rs. {amount / CR:g} Crore"
    return f"Rs. {amount // L} Lakhs"


# --- clauses: text + the labels it carries ----------------------------------------------


@dataclass
class Clause:
    """A criterion's text and the requirement labels it states. A table row's
    `cells` are [criterion name, requirement]; its quote is the requirement cell."""

    text: str
    labels: list[dict[str, Any]]
    name: str = ""
    cell: str = ""


DOC_NAMES: dict[CompanyDocType, str] = {
    CompanyDocType.GST: "GST registration certificate",
    CompanyDocType.PAN: "PAN card",
    CompanyDocType.ISO: "ISO 9001:2015 certificate",
    CompanyDocType.OEM_AUTHORIZATION: "Manufacturer's Authorisation Form (MAF) from the OEM",
    CompanyDocType.UDYAM: "Udyam Registration Certificate",
    CompanyDocType.AUDITED_FINANCIALS: "audited balance sheets for the last three financial years",
    CompanyDocType.ITR: "Income Tax Returns for the last three assessment years",
}

YEARS = {3: "three", 5: "five", 7: "seven"}


@dataclass
class Spec:
    id: str
    title: str
    organization: str
    value: int | None
    work: str  # scope boilerplate key
    tests: str
    criteria: list[Clause]
    layout: Literal["text", "table", "annexure", "scanned"] = "text"
    filler: int = 1  # pages of scope/specifications before the criteria
    deadline_days: int = 30
    harsh: list[str] = field(default_factory=list)  # high-risk clause keys
    annexure_criteria: list[Clause] = field(default_factory=list)  # for contradictions
    corrigendum: list[tuple[str, Any]] = field(default_factory=list)
    corrigendum_scanned: bool = False
    boq_prices: bool = False


class Writer:
    """Phrases clauses for one tender; wording choices are seeded by its id."""

    def __init__(self, tender_id: str) -> None:
        self.rng = random.Random(tender_id)

    def pick(self, options: list[str]) -> str:
        return self.rng.choice(options)

    def turnover(self, amount: int, years: int = 3, style: AmountStyle | None = None) -> Clause:
        a = money(amount, style or self.pick_style())
        y = YEARS[years]
        text = self.pick(
            [
                f"Minimum average annual turnover of the bidder during the last {y} financial "
                f"years shall be {a}.",
                f"The bidder should have an average annual financial turnover of at least {a} "
                f"during the last {y} years, ending 31st March of the previous financial year.",
                f"Bidders whose average annual turnover over the preceding {y} financial years "
                f"is below {a} shall not be considered.",
                f"Average annual turnover of the bidding firm for the last {y} ({years}) "
                f"financial years should not be less than {a}, duly certified by a Chartered "
                "Accountant.",
            ]
        )
        cell = f"Average annual turnover in the last {y} financial years: minimum {a}"
        label = {
            "kind": "turnover",
            "text": f"Average annual turnover of at least {money(amount, 'lakh')} over {years} years",
            "min_turnover_inr": amount,
            "turnover_years": years,
        }
        return self._both(text, cell, "Financial turnover", [label])

    def net_worth(self, amount: int) -> Clause:
        a = money(amount, self.pick_style())
        text = self.pick(
            [
                f"The net worth of the bidder as on 31.03.2025 should be positive and not less "
                f"than {a}.",
                f"Bidder must have a minimum net worth of {a} as per the latest audited balance "
                "sheet.",
            ]
        )
        cell = f"Net worth as per the latest audited balance sheet: not less than {a}"
        label = {
            "kind": "net_worth",
            "text": f"Net worth of at least {money(amount, 'lakh')}",
            "min_net_worth_inr": amount,
        }
        return self._both(text, cell, "Net worth", [label])

    def experience(
        self,
        n: int,
        amount: int,
        years: int,
        government: bool,
        similar: str,
        kinds: list[str],
    ) -> Clause:
        a = money(amount, self.pick_style())
        y = YEARS[years]
        client = (
            "any Central or State Government department, PSU or autonomous body"
            if government
            else "any Government or private organisation"
        )
        orders = "one similar order" if n == 1 else f"{_words(n).lower()} ({n}) similar orders"
        text = self.pick(
            [
                f"The bidder must have successfully completed at least {orders} of value not "
                f"less than {a} each for {client} during the last {y} years. Similar work means "
                f"{similar}.",
                f"Experience: the bidder should have executed {orders} of {similar}, each of "
                f"value {a} or more, during the last {y} years for {client}.",
                f"Bidder should have completed {orders} in the last {y} financial years, the "
                f"value of each order being at least {a}, for {client}. Similar work: {similar}.",
            ]
        )
        cell = (
            f"{n} order(s) of {similar}, each of {a} or more, in the last {y} years "
            f"({'Government / PSU clients' if government else 'any client'})"
        )
        label = {
            "kind": "experience",
            "text": f"{n} similar order(s) of {money(amount, 'lakh')} each in {years} years"
            + (" for government clients" if government else ""),
            "min_similar_projects": n,
            "min_project_value_inr": amount,
            "experience_years": years,
            "government_clients_only": government,
            "work_kinds": kinds,
        }
        return self._both(text, cell, "Similar work experience", [label])

    def certificate(self, *docs: CompanyDocType, mandatory: bool = True) -> Clause:
        names = [DOC_NAMES[d] for d in docs]
        joined = " and ".join(names)
        text = self.pick(
            [
                f"The bidder must hold a valid {joined}.",
                f"A self-attested copy of the bidder's {joined} shall be uploaded with the bid.",
                f"Submission of the {joined} is mandatory.",
            ]
        )
        labels = [
            {"kind": "certificate", "text": f"Valid {DOC_NAMES[d]}", "doc_type": d.value}
            for d in docs
        ]
        return self._both(text, f"Valid {joined}", "Registration / certificates", labels)

    def iso_on_deadline(self) -> Clause:
        text = (
            "The bidder must possess a valid ISO 9001:2015 certificate, which must remain valid "
            "on the bid end date."
        )
        label = {
            "kind": "certificate",
            "text": "ISO 9001 valid on the bid end date",
            "doc_type": "iso",
        }
        return self._both(text, "ISO 9001:2015, valid on the bid end date", "Quality", [label])

    def oem(self) -> Clause:
        text = (
            "Bidders who are not the Original Equipment Manufacturer must submit a "
            "Manufacturer's Authorisation Form (MAF) from the OEM for the offered products."
        )
        label = {
            "kind": "certificate",
            "text": "OEM authorisation (MAF) for the offered products",
            "doc_type": "oem_authorization",
        }
        return self._both(
            text, "MAF from the OEM for offered products", "OEM authorisation", [label]
        )

    def udyam_exemption(self) -> Clause:
        text = (
            "Micro and Small Enterprises registered with Udyam are exempted from submitting EMD "
            "on uploading a valid Udyam Registration Certificate."
        )
        label = {
            "kind": "certificate",
            "text": "Udyam certificate for EMD exemption (optional)",
            "doc_type": "udyam",
            "mandatory": False,
        }
        return self._both(text, "Udyam certificate (for EMD exemption)", "MSE exemption", [label])

    def iso_preferred(self) -> Clause:
        text = (
            "Preference will be given to bidders holding an ISO 9001:2015 certificate; "
            "this is not mandatory."
        )
        label = {
            "kind": "certificate",
            "text": "ISO 9001 certificate (preferred, not mandatory)",
            "doc_type": "iso",
            "mandatory": False,
        }
        return self._both(text, "ISO 9001:2015 (preferred)", "Quality", [label])

    def technical(self, text: str, summary: str, kind: ReqKind = "technical") -> Clause:
        return self._both(text, text, "Other conditions", [{"kind": kind, "text": summary}])

    def pick_style(self) -> AmountStyle:
        styles: list[AmountStyle] = ["lakh", "lakh", "digits", "crore"]
        return self.rng.choice(styles)

    @staticmethod
    def _both(text: str, cell: str, name: str, labels: list[dict[str, Any]]) -> Clause:
        return Clause(text, labels, name=name, cell=cell)


# --- boilerplate ------------------------------------------------------------------

SCOPE = {
    "desktops": (
        "Supply, installation and commissioning of desktop computers with UPS at district "
        "offices, including loading of licensed operating system and antivirus.",
        [
            ["Processor", "Intel Core i5 (13th gen) or better"],
            ["Memory", "16 GB DDR5"],
            ["Storage", "512 GB NVMe SSD"],
            ["Monitor", "23.8 inch FHD IPS"],
        ],
    ),
    "laptops": (
        "Supply of laptops and laser printers to field offices, with onsite warranty.",
        [
            ["Processor", "Intel Core i7 or AMD Ryzen 7"],
            ["Memory", "16 GB"],
            ["Display", "14 inch FHD anti-glare"],
            ["Battery", "6 hours minimum"],
        ],
    ),
    "cctv": (
        "Supply, installation, testing and commissioning of IP CCTV cameras, network video "
        "recorders and a monitoring station, with five years of maintenance.",
        [
            ["Camera", "4 MP IP bullet / dome, IR 30 m"],
            ["NVR", "32 channel, H.265"],
            ["Storage", "30 days at 15 fps"],
            ["Monitoring", "43 inch display, 2 workstations"],
        ],
    ),
    "networking": (
        "Design, supply and installation of a campus LAN: structured cabling, switches, "
        "Wi-Fi access points and a network management system.",
        [
            ["Core switch", "L3, 48 x 10G SFP+"],
            ["Access switch", "L2, 24 x 1G PoE+"],
            ["Wi-Fi", "Wi-Fi 6 access points"],
            ["Cabling", "Cat 6A, OM4 fibre backbone"],
        ],
    ),
    "electrical": (
        "Internal electrification of office buildings: wiring, distribution boards, "
        "earthing and light fittings, as per CPWD specifications.",
        [
            ["Wiring", "FRLS copper, 1.5 / 2.5 / 4 sq mm"],
            ["Boards", "TPN DB with MCBs"],
            ["Earthing", "Chemical earthing, 2 pits per block"],
            ["Fittings", "LED, 36 W"],
        ],
    ),
    "ups": (
        "Supply and installation of online UPS systems with battery banks at branch offices.",
        [
            ["Rating", "10 kVA online double conversion"],
            ["Backup", "60 minutes at full load"],
            ["Battery", "SMF VRLA, 5 years design life"],
            ["Monitoring", "SNMP card"],
        ],
    ),
    "amc": (
        "Comprehensive annual maintenance of computers, printers and peripherals at all "
        "offices, including spare parts and a resident engineer.",
        [
            ["Assets", "820 desktops, 140 printers, 60 scanners"],
            ["Response", "4 hours"],
            ["Resolution", "Next business day"],
            ["Uptime", "98% per quarter"],
        ],
    ),
    "peripherals": (
        "Supply of computer peripherals: keyboards, mice, webcams and headsets.",
        [
            ["Keyboard", "USB, full size"],
            ["Mouse", "USB optical"],
            ["Webcam", "1080p with microphone"],
            ["Headset", "USB, noise cancelling"],
        ],
    ),
    "furniture": (
        "Supply and installation of modular office furniture: workstations, chairs and "
        "storage units.",
        [
            ["Workstation", "1200 x 600 mm, pre-laminated board"],
            ["Chair", "Mesh back, BIFMA"],
            ["Storage", "Steel, 4 drawer"],
            ["Finish", "Powder coated"],
        ],
    ),
}

INSTRUCTIONS = [
    "Bids shall be submitted online only. Physical bids will not be accepted under any "
    "circumstances, and bids received after the deadline will be rejected.",
    "The bidder shall examine all instructions, forms, terms and specifications in the bid "
    "document. Failure to furnish all information required may result in rejection.",
    "The Buyer reserves the right to accept or reject any bid, and to annul the bidding "
    "process at any time before award, without incurring any liability.",
    "Conditional bids shall not be accepted. All prices shall be quoted in Indian Rupees "
    "inclusive of all taxes and duties.",
]

NORMAL_TERMS = [
    "Performance Security of 3% of the contract value shall be submitted within 15 days of "
    "the award of contract.",
    "Liquidated damages at 0.5% of the order value per week of delay, subject to a maximum of "
    "5%, may be levied for delayed delivery.",
    "Payment of 90% will be released within 30 days of successful installation, and the "
    "balance 10% after final acceptance.",
    "Delivery and installation shall be completed within 45 days from the date of the supply "
    "order.",
    "Comprehensive onsite warranty of three years shall be provided from the date of acceptance.",
]

HARSH = {
    "blacklisting": "If the bidder withdraws its bid after the deadline or fails to supply, it "
    "shall be blacklisted from all tenders of the Department for a period of three years.",
    "ld20": "Liquidated damages at 1% of the contract value per week of delay shall be levied, "
    "subject to a maximum of 20% of the contract value.",
    "termination": "The Buyer may terminate the contract at any time without assigning any "
    "reason and without any compensation to the supplier.",
    "unlimited": "The supplier shall be liable without any limit for all losses, direct or "
    "indirect, suffered by the Buyer, and penalties may extend to 25% of the contract value.",
}


# --- building a tender ----------------------------------------------------------------


class Draft:
    def __init__(self) -> None:
        self.docs: dict[DocKind, list[Page]] = {}
        self.labels: list[dict[str, Any]] = []
        self.numbers: dict[int, str] = {}  # label index -> clause number, for corrigenda

    def page(self, kind: DocKind, scanned: bool = False, noisy: bool = False) -> Page:
        page = Page(blocks=[], scanned=scanned or noisy, noisy=noisy)
        self.docs.setdefault(kind, []).append(page)
        return page

    def at(self, kind: DocKind) -> int:
        return len(self.docs[kind])

    def add(self, kind: DocKind, clause: Clause, quote: str) -> list[int]:
        idx = []
        for label in clause.labels:
            self.labels.append(
                {
                    **label,
                    "document": kind,
                    "page": self.at(kind),
                    "quote": quote,
                }
            )
            idx.append(len(self.labels) - 1)
        return idx

    def criteria_text(self, kind: DocKind, page: Page, section: int, clauses: list[Clause]) -> None:
        for i, c in enumerate(clauses, start=1):
            number = f"{section}.{i}"
            page.blocks.append(Block(type="para", text=f"{number} {c.text}"))
            for j in self.add(kind, c, c.text):
                self.numbers[j] = number

    def criteria_table(self, kind: DocKind, page: Page, clauses: list[Clause]) -> None:
        rows = [["S.No", "Criterion", "Requirement"]]
        for i, c in enumerate(clauses, start=1):
            rows.append([str(i), c.name, c.cell])
            for j in self.add(kind, c, c.cell):
                self.numbers[j] = f"S.No {i} of the criteria table"
        page.blocks.append(Block(type="table", widths=[40, 150, 293], rows=rows))


def build(spec: Spec) -> TenderLabel:
    d = Draft()
    w = spec
    scope, specs = SCOPE[w.work]

    p = d.page("main")
    p.blocks += [
        Block(type="heading", text="NOTICE INVITING TENDER"),
        Block(
            type="para",
            text=f"{w.organization} invites online bids for: {w.title}. Scope: {scope}",
        ),
    ]
    if w.value:
        p.blocks.append(
            Block(type="para", text=f"Estimated cost of the work: {money(w.value, 'digits')}.")
        )
    emd = max(round((w.value or 10 * L) * 0.02 / 1000) * 1000, 10_000)
    p.blocks += [
        Block(
            type="para",
            text=f"Earnest Money Deposit (EMD): {money(emd, 'digits')}, through the portal's "
            "online payment gateway.",
        ),
        *(Block(type="para", text=t) for t in INSTRUCTIONS[:2]),
    ]

    for i in range(w.filler):
        p = d.page("main")
        if i % 2 == 0:
            p.blocks += [
                Block(type="heading", text="TECHNICAL SPECIFICATIONS"),
                Block(
                    type="table",
                    widths=[160, 323],
                    rows=[["Item", "Minimum specification"], *specs],
                ),
                Block(type="para", text=INSTRUCTIONS[2]),
            ]
        else:
            p.blocks += [
                Block(type="heading", text="GENERAL INSTRUCTIONS TO BIDDERS"),
                *(Block(type="para", text=t) for t in INSTRUCTIONS),
            ]

    section = 2 + w.filler
    if w.layout in ("text", "scanned"):
        p = d.page("main", scanned=w.layout == "scanned")
        p.blocks.append(Block(type="heading", text=f"SECTION {section}: ELIGIBILITY CRITERIA"))
        d.criteria_text("main", p, section, w.criteria)
    elif w.layout == "table":
        p = d.page("main")
        p.blocks += [
            Block(type="heading", text=f"SECTION {section}: PRE-QUALIFICATION CRITERIA"),
            Block(
                type="para",
                text="Bidders must meet every criterion below. A bid failing any one "
                "criterion will be rejected at technical evaluation.",
            ),
        ]
        d.criteria_table("main", p, w.criteria)
    else:  # annexure
        p = d.page("main")
        p.blocks += [
            Block(type="heading", text=f"SECTION {section}: ELIGIBILITY"),
            Block(
                type="para",
                text="Bidders must meet the pre-qualification criteria given in Annexure A. "
                "Documentary evidence for each criterion shall be uploaded.",
            ),
        ]
    if w.annexure_criteria or w.layout == "annexure":
        a = d.page("annexure")
        a.blocks += [
            Block(type="heading", text="ANNEXURE A: PRE-QUALIFICATION CRITERIA"),
            Block(type="para", text="The bidder shall meet the following criteria."),
        ]
        d.criteria_table(
            "annexure", a, w.criteria if w.layout == "annexure" else w.annexure_criteria
        )

    p = d.page("main")
    terms = list(NORMAL_TERMS) + [HARSH[h] for h in w.harsh]
    p.blocks += [
        Block(type="heading", text=f"SECTION {section + 1}: COMMERCIAL TERMS"),
        *(Block(type="para", text=f"{section + 1}.{i} {t}") for i, t in enumerate(terms, 1)),
    ]
    if w.boq_prices:
        p = d.page("main")
        p.blocks += [
            Block(type="heading", text="BILL OF QUANTITIES (for reference)"),
            Block(
                type="table",
                widths=[40, 240, 60, 143],
                rows=[
                    ["Item", "Description", "Qty", "Estimated amount"],
                    ["1", "Desktop computer as per specification", "150", money(90 * L, "digits")],
                    ["2", "UPS 1 kVA", "150", money(12 * L, "digits")],
                    ["3", "Installation and warranty", "1 lot", money(8 * L, "digits")],
                ],
            ),
        ]

    if w.corrigendum:
        p = d.page("corrigendum", scanned=w.corrigendum_scanned)
        p.blocks += [
            Block(type="heading", text="CORRIGENDUM No. 1"),
            Block(type="para", text=f"Reference: {w.title}, issued by {w.organization}."),
        ]
        for n, (op, arg) in enumerate(w.corrigendum, start=1):
            if op == "deadline":
                p.blocks.append(
                    Block(
                        type="para",
                        text=f"{n}. The bid end date is extended by {arg} days. The time of "
                        "opening of bids is changed accordingly.",
                    )
                )
            elif op == "amend":
                target, clause = arg  # index into spec.criteria, new clause
                old = d.labels[target]
                old["superseded"] = True
                text = f"Clause {d.numbers[target]} is amended to read: {clause.text}"
                p.blocks.append(Block(type="para", text=f"{n}. {text}"))
                d.add("corrigendum", clause, clause.text)
            elif op == "add":
                text = f"The following is added to the eligibility criteria: {arg.text}"
                p.blocks.append(Block(type="para", text=f"{n}. {text}"))
                d.add("corrigendum", arg, arg.text)
        p.blocks.append(
            Block(
                type="para",
                text=f"{len(w.corrigendum) + 1}. All other terms and conditions remain unchanged.",
            )
        )

    return finish(
        d,
        id=w.id,
        title=w.title,
        organization=w.organization,
        value=w.value,
        deadline_days=w.deadline_days,
        tests=w.tests,
        high_risk=bool(w.harsh),
    )


def finish(
    d: Draft,
    *,
    id: str,
    title: str,
    organization: str,
    value: int | None,
    tests: str,
    high_risk: bool,
    deadline_days: int = 30,
    suite: Literal["core", "hard"] = "core",
) -> TenderLabel:
    """Turn a written draft into a labelled tender, with the oracle's verdicts."""
    reqs = [ExpectedRequirement(id=f"R{i}", **lab) for i, lab in enumerate(d.labels, start=1)]
    order: list[DocKind] = ["main", "annexure", "corrigendum"]
    tender = TenderLabel(
        id=id,
        suite=suite,
        title=title,
        organization=organization,
        value_inr=value,
        deadline_days=deadline_days,
        tests=tests,
        documents=[TenderDocument(kind=k, pages=d.docs[k]) for k in order if k in d.docs],
        requirements=reqs,
        high_risk=high_risk,
        expected={k: "bid" for k in COMPANY_KEYS},  # filled in by the oracle below
    )
    companies = load_companies()
    today = date(2026, 1, 1)  # any date: every date in the dataset is relative
    tender.expected = {k: expected_verdict(tender, companies[k], today) for k in COMPANY_KEYS}
    return tender


# --- the 30 tenders ----------------------------------------------------------------------


def specs() -> list[Spec]:
    out: list[Spec] = []

    # Each spec's criteria are written with a Writer seeded by its id, so the
    # wording is stable whatever order the specs are built in.
    def spec(id: str, make: Any, **kw: Any) -> None:
        w = Writer(id)
        kw.update(make(w))
        out.append(Spec(id=id, **kw))

    spec(
        "T01",
        lambda w: {
            "criteria": [
                w.turnover(50 * L),
                w.experience(
                    2, 20 * L, 3, True, "supply of desktop or laptop computers", ["it_hardware"]
                ),
                w.certificate(D.GST, D.PAN),
                w.certificate(D.ISO),
                w.udyam_exemption(),
            ]
        },
        title="Supply of 120 desktop computers with UPS",
        organization="District Collectorate, Satara",
        value=72 * L,
        work="desktops",
        tests="Baseline: plain-text criteria, one optional (EMD exemption).",
    )
    spec(
        "T02",
        lambda w: {
            "criteria": [
                w.turnover(1 * CR),
                w.experience(
                    2,
                    30 * L,
                    5,
                    True,
                    "supply, installation and commissioning of CCTV surveillance systems",
                    ["cctv"],
                ),
                w.iso_on_deadline(),
                w.oem(),
                w.technical(
                    "The bidder must have a functional service centre in Maharashtra, with address proof to be submitted.",
                    "Service centre in Maharashtra",
                ),
            ]
        },
        title="CCTV surveillance at 40 metro stations",
        organization="Pune Metro Rail Project",
        value=3 * CR,
        work="cctv",
        layout="table",
        filler=2,
        tests="Criteria in a ruled table; a technical criterion only a person can check.",
    )
    spec(
        "T03",
        lambda w: {
            "criteria": [
                w.turnover(30 * L),
                w.experience(
                    1,
                    15 * L,
                    3,
                    False,
                    "LAN, structured cabling or networking work",
                    ["networking"],
                ),
                w.certificate(D.GST, D.PAN),
            ]
        },
        title="Campus LAN for a government polytechnic",
        organization="Directorate of Technical Education",
        value=40 * L,
        work="networking",
        tests="Experience from any client type (private counts).",
    )
    spec(
        "T04",
        lambda w: {"criteria": [w.turnover(10 * L), w.certificate(D.GST), w.udyam_exemption()]},
        title="Supply of 12 laser printers",
        organization="Tahsildar Office, Haveli",
        value=8 * L,
        work="laptops",
        filler=0,
        tests="Small tender every company can bid for.",
    )
    spec(
        "T05",
        lambda w: {
            "criteria": [
                w.turnover(1 * CR),
                w.experience(1, 20 * L, 3, True, "supply of computer hardware", ["it_hardware"]),
                w.certificate(D.ISO),
            ],
            "corrigendum": [("amend", (0, w.turnover(60 * L)))],
        },
        title="Supply of desktops to 30 schools",
        organization="Zilla Parishad Kolhapur",
        value=90 * L,
        work="desktops",
        tests="Corrigendum lowers the turnover threshold: only the amended one counts.",
    )
    spec(
        "T06",
        lambda w: {
            "criteria": [
                w.turnover(40 * L),
                w.experience(2, 20 * L, 5, True, "electrical installation work", ["electrical"]),
                w.certificate(D.GST),
                w.certificate(D.ISO),
            ]
        },
        title="Internal electrification of 3 hostel blocks",
        organization="Social Welfare Department",
        value=65 * L,
        work="electrical",
        layout="scanned",
        tests="The eligibility page is a scan with no text layer: needs OCR.",
    )
    spec(
        "T07",
        lambda w: {
            "criteria": [
                _group(w.turnover(50 * L), "turnover"),
                w.experience(1, 25 * L, 3, True, "supply of computers", ["it_hardware"]),
                w.certificate(D.GST),
            ],
            "annexure_criteria": [_group(w.turnover(1 * CR, style="crore"), "turnover")],
        },
        title="Supply of computers for e-office rollout",
        organization="Revenue Department",
        value=1 * CR,
        work="desktops",
        tests="Main tender and annexure give different turnover thresholds (contradiction).",
    )
    spec(
        "T08",
        lambda w: {
            "criteria": [
                w.turnover(25 * L),
                w.experience(1, 10 * L, 3, False, "supply of UPS systems", ["ups"]),
                w.certificate(D.GST, D.PAN),
            ]
        },
        title="Online UPS for 18 branch offices",
        organization="District Central Co-operative Bank",
        value=30 * L,
        work="ups",
        harsh=["blacklisting", "ld20"],
        tests="High-risk terms: blacklisting and 20% liquidated damages.",
    )
    spec(
        "T09",
        lambda w: {
            "criteria": [
                w.turnover(2 * CR),
                w.net_worth(50 * L),
                w.experience(
                    2, 1 * CR, 3, True, "supply of laptops or desktop computers", ["it_hardware"]
                ),
                w.oem(),
            ]
        },
        title="Supply of 900 laptops for teachers",
        organization="Samagra Shiksha Maharashtra",
        value=5 * CR,
        work="laptops",
        layout="table",
        tests="Large tender: turnover, net worth and high-value experience in a table.",
    )
    spec(
        "T10",
        lambda w: {
            "criteria": [
                w.turnover(50 * L),
                w.experience(
                    2,
                    20 * L,
                    3,
                    True,
                    "comprehensive annual maintenance of computers and peripherals",
                    ["it_amc"],
                ),
                w.certificate(D.GST, D.PAN),
                w.certificate(D.ISO),
            ]
        },
        title="Comprehensive AMC of IT assets",
        organization="Divisional Commissioner Office",
        value=45 * L,
        work="amc",
        tests="Even the strong company lacks a second AMC order.",
    )
    spec(
        "T11",
        lambda w: {
            "criteria": [
                w.turnover(75 * L),
                w.experience(2, 20 * L, 3, True, "CCTV installation", ["cctv"]),
                w.certificate(D.ISO),
            ]
        },
        title="CCTV at 60 government schools",
        organization="School Education Department",
        value=80 * L,
        work="cctv",
        filler=5,
        tests="Long document: criteria on page 7, after five pages of boilerplate.",
    )
    spec(
        "T12",
        lambda w: {
            "criteria": [
                w.turnover(2 * CR),
                w.experience(1, 80 * L, 3, True, "supply of computer hardware", ["it_hardware"]),
                w.oem(),
                w.certificate(D.GST),
            ]
        },
        title="Desktops and UPS for 150 offices",
        organization="Land Records Department",
        value=1 * CR + 10 * L,
        work="desktops",
        layout="table",
        boq_prices=True,
        tests="BoQ with rupee amounts that are not requirements (distractors).",
    )
    spec(
        "T13",
        lambda w: {
            "criteria": [w.turnover(20 * L), w.certificate(D.GST, D.PAN), w.iso_preferred()]
        },
        title="CCTV for a district hospital",
        organization="Civil Hospital, Sangli",
        value=12 * L,
        work="cctv",
        filler=0,
        tests="An optional (preferred) criterion that must not block a bid.",
    )
    spec(
        "T14",
        lambda w: {
            "criteria": [
                w.turnover(40 * L),
                w.experience(
                    1, 15 * L, 3, False, "networking or structured cabling", ["networking"]
                ),
                w.certificate(D.GST),
            ],
            "corrigendum": [("add", w.oem())],
        },
        title="Wi-Fi for the collectorate campus",
        organization="District Collectorate, Nagpur",
        value=35 * L,
        work="networking",
        tests="Corrigendum adds a new criterion (OEM authorisation).",
    )
    spec(
        "T15",
        lambda w: {
            "criteria": [
                w.turnover(60 * L),
                w.experience(
                    2,
                    25 * L,
                    5,
                    True,
                    "electrical or networking works",
                    ["electrical", "networking"],
                ),
                w.certificate(D.GST),
                w.certificate(CompanyDocType.AUDITED_FINANCIALS),
            ]
        },
        title="Electrical and data cabling for a new court building",
        organization="Public Works Department",
        value=95 * L,
        work="electrical",
        layout="annexure",
        tests="Criteria only in an annexure; main tender just points to it.",
    )
    spec(
        "T16",
        lambda w: {
            "criteria": [
                w.turnover(30 * L),
                w.certificate(D.GST, D.PAN),
                w.technical(
                    "The bidder must have its registered office in the State of Karnataka.",
                    "Registered office in Karnataka",
                ),
            ]
        },
        title="Supply of networking equipment",
        organization="Karnataka State Data Centre",
        value=50 * L,
        work="networking",
        tests="Location criterion no profile field can check.",
    )
    spec(
        "T17",
        lambda w: {
            "criteria": [
                w.turnover(50 * L),
                w.experience(1, 30 * L, 3, True, "CCTV surveillance", ["cctv"]),
                w.certificate(D.GST),
            ]
        },
        title="CCTV at bus depots",
        organization="State Road Transport Corporation",
        value=60 * L,
        work="cctv",
        harsh=["termination"],
        tests="High-risk term: termination without compensation.",
    )
    spec(
        "T18",
        lambda w: {"criteria": [w.certificate(D.GST, D.PAN)]},
        title="Supply of keyboards, mice and webcams",
        organization="Gram Panchayat Hinjewadi",
        value=3 * L,
        work="peripherals",
        filler=0,
        tests="Almost no criteria: everyone can bid.",
    )
    spec(
        "T19",
        lambda w: {"criteria": [w.turnover(40 * L, years=5), w.certificate(D.GST)]},
        title="Supply of desktops to a university",
        organization="Shivaji University",
        value=50 * L,
        work="desktops",
        tests="Turnover over five years; the profiles have three, so a person must check.",
    )
    spec(
        "T20",
        lambda w: {
            "criteria": [
                w.turnover(15 * L),
                w.certificate(CompanyDocType.ITR),
                w.certificate(CompanyDocType.AUDITED_FINANCIALS),
                w.certificate(D.GST),
            ]
        },
        title="Supply of webcams and headsets",
        organization="District Court, Pune",
        value=10 * L,
        work="peripherals",
        filler=0,
        tests="Financial documents as certificates.",
    )
    spec(
        "T21",
        lambda w: {
            "criteria": [
                w.turnover(40 * L),
                w.experience(1, 25 * L, 3, True, "CCTV installation", ["cctv"]),
                w.certificate(D.ISO),
            ],
            "corrigendum": [("deadline", 14)],
        },
        title="CCTV at sub-registrar offices",
        organization="Inspector General of Registration",
        value=45 * L,
        work="cctv",
        deadline_days=44,
        tests="Corrigendum that only extends the deadline: criteria unchanged.",
    )
    spec(
        "T22",
        lambda w: {
            "criteria": [
                w.turnover(75 * L, style="words"),
                w.experience(
                    2,
                    30 * L,
                    5,
                    False,
                    "supply of UPS systems or electrical installation",
                    ["ups", "electrical"],
                ),
                w.certificate(D.GST),
            ]
        },
        title="UPS and electrical works at 25 offices",
        organization="Maharashtra State Electricity Distribution Co.",
        value=70 * L,
        work="ups",
        tests="Amount written in words as well as digits.",
    )
    spec(
        "T23",
        lambda w: {
            "criteria": [
                w.turnover(125 * L, style="crore"),
                w.experience(1, 50 * L, 3, True, "networking", ["networking"]),
                w.certificate(D.GST, D.PAN),
            ]
        },
        title="Network upgrade for a medical college",
        organization="Medical Education Department",
        value=1 * CR + 50 * L,
        work="networking",
        tests="Crore with decimals (INR 1.25 Crore).",
    )
    spec(
        "T24",
        lambda w: {
            "criteria": [
                w.turnover(50 * L),
                w.experience(1, 20 * L, 3, True, "CCTV surveillance", ["cctv"]),
                w.certificate(D.GST),
            ]
        },
        title="CCTV for a smart city corridor",
        organization="Smart City Development Corporation",
        value=55 * L,
        work="cctv",
        harsh=["unlimited"],
        tests="High-risk: unlimited liability, 25% penalties.",
    )
    spec(
        "T25",
        lambda w: {
            "criteria": [
                w.turnover(15 * L),
                w.experience(1, 10 * L, 7, True, "electrical works", ["electrical"]),
                w.certificate(D.GST, D.PAN),
                w.udyam_exemption(),
            ]
        },
        title="Electrical maintenance of a rest house",
        organization="Public Works Division, Wai",
        value=12 * L,
        work="electrical",
        filler=0,
        tests="Seven-year experience window.",
    )
    spec(
        "T26",
        lambda w: {
            "criteria": [
                w.turnover(60 * L),
                w.net_worth(20 * L),
                w.experience(2, 25 * L, 5, True, "electrical installation", ["electrical"]),
                w.certificate(D.GST),
            ]
        },
        title="Electrification of an industrial training institute",
        organization="Directorate of Vocational Training",
        value=80 * L,
        work="electrical",
        layout="table",
        tests="Net worth and turnover together in a table.",
    )
    spec(
        "T27",
        lambda w: {
            "criteria": [
                w.turnover(50 * L),
                _group(
                    w.experience(2, 30 * L, 5, True, "CCTV surveillance systems", ["cctv"]),
                    "experience",
                ),
                w.certificate(D.GST),
            ],
            "annexure_criteria": [
                _group(
                    w.experience(3, 30 * L, 5, True, "CCTV surveillance systems", ["cctv"]),
                    "experience",
                )
            ],
        },
        title="CCTV at railway goods sheds",
        organization="Central Railway, Pune Division",
        value=90 * L,
        work="cctv",
        tests="Main tender asks for two orders, the annexure for three.",
    )
    spec(
        "T28",
        lambda w: {
            "criteria": [
                w.turnover(50 * L),
                w.experience(1, 50 * L, 3, True, "CCTV surveillance", ["cctv"]),
                w.certificate(D.GST),
            ],
            "corrigendum": [
                ("amend", (1, w.experience(1, 30 * L, 3, True, "CCTV surveillance", ["cctv"])))
            ],
            "corrigendum_scanned": True,
        },
        title="CCTV for a district court complex",
        organization="District Court, Kolhapur",
        value=60 * L,
        work="cctv",
        tests="Scanned corrigendum lowers the experience value.",
    )
    spec(
        "T29",
        lambda w: {
            "criteria": [
                w.turnover(30 * L),
                w.experience(2, 10 * L, 3, True, "supply of office furniture", ["furniture"]),
                w.certificate(D.GST),
            ]
        },
        title="Modular furniture for a new office",
        organization="Sales Tax Department",
        value=40 * L,
        work="furniture",
        tests="Work outside every company's field.",
    )
    spec(
        "T30",
        lambda w: {
            "criteria": [
                w.turnover(3 * CR),
                w.net_worth(1 * CR),
                w.experience(2, 50 * L, 3, True, "CCTV surveillance systems", ["cctv"]),
                w.iso_on_deadline(),
                w.oem(),
                w.technical(
                    "The bidder must operate a 24x7 helpdesk in Pune for the duration of the contract.",
                    "24x7 helpdesk in Pune",
                ),
                w.technical(
                    "The bidder shall not be blacklisted by any Government department; an affidavit to this effect shall be submitted.",
                    "Non-blacklisting affidavit",
                    kind="other",
                ),
            ]
        },
        title="Integrated CCTV and command centre",
        organization="Pune Municipal Corporation",
        value=6 * CR,
        work="cctv",
        filler=2,
        tests="Many criteria at once, including two only a person can check.",
    )
    return out


def _group(clause: Clause, name: str) -> Clause:
    for label in clause.labels:
        label["conflict_group"] = name
    return clause


def main() -> None:
    root = DATASET / "tenders"
    root.mkdir(parents=True, exist_ok=True)
    from evals.dataset.hard import hard_tenders  # hard.py builds on this module

    for tender in [*(build(spec) for spec in specs()), *hard_tenders()]:
        data = tender.model_dump(mode="json", exclude_defaults=True)
        data["expected"] = {k: str(v) for k, v in tender.expected.items()}
        (root / f"{tender.id}.yaml").write_text(
            "# Generated by evals/dataset/author.py: edit the spec there, not this file.\n"
            + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)
        )
        render_tender(tender)
        print(f"{tender.id}  {dict(tender.expected)}  {tender.tests}")


if __name__ == "__main__":
    main()
