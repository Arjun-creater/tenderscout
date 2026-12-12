"""The hard suite, T31-T40: what real tenders do that the core 30 don't.

The core set turned out too clean: a cheap model scored the same as the
perfect reader. These ten are built around specific ways a real reading
goes wrong:

- length: 20-50 page documents, criteria scattered far apart, more text
  than the extraction context budget, so retrieval has to find them;
- poor scans: skewed, speckled, lower resolution (OCR errors);
- alternatives: "3 works of 40%, OR 2 of 50%, OR 1 of 80% of the estimated
  cost", stated as percentages of a figure on another page;
- traps: the OEM's turnover (not the bidder's); ISO 27001 next to ISO 9001;
  a relaxation that waives criteria for Micro and Small Enterprises;
- structure: criteria split into sub-clauses, amounts in a "Rs. in Lakhs"
  column, a cross-reference to an annexure, a corrigendum that amends one
  value inside a table.

Each tender is a small function, because each is laid out differently.
Like the core set, the expected verdicts come from evals/oracle.py.
"""

# ruff: noqa: E501

from collections.abc import Callable
from typing import Any

from db.models.enums import CompanyDocType as D
from evals.dataset.author import (
    CR,
    HARSH,
    INSTRUCTIONS,
    NORMAL_TERMS,
    SCOPE,
    Clause,
    Draft,
    L,
    Writer,
    finish,
    money,
)
from evals.schema import Block, DocKind, Page, TenderLabel

# General conditions of contract: filler that reads like a real tender, so a
# long document is long the way real ones are (and not one paragraph repeated).
GCC = [
    "Definitions. In this contract, 'Buyer' means the department placing the order and "
    "'Supplier' means the firm whose bid is accepted.",
    "Language. The bid and all correspondence shall be in English. Documents in any other "
    "language shall be accompanied by a certified English translation.",
    "Validity of bids. Bids shall remain valid for 120 days from the bid end date. A bid "
    "valid for a shorter period shall be rejected as non-responsive.",
    "Clarifications. Bidders may seek clarifications through the portal up to seven days "
    "before the bid end date. Replies will be published for all bidders.",
    "Pre-bid meeting. A pre-bid meeting will be held online; the link will be published on "
    "the portal two days in advance.",
    "Packing and marking. Goods shall be packed to prevent damage in transit and marked with "
    "the order number and consignee address.",
    "Inspection. The Buyer may inspect the goods at the Supplier's premises or at the "
    "consignee site. Rejected goods shall be replaced at the Supplier's cost.",
    "Insurance. Goods shall be insured by the Supplier until they are accepted at site.",
    "Taxes. Prices are inclusive of GST. Any change in statutory taxes after the bid end date "
    "shall be borne by the Buyer.",
    "Force majeure. Neither party shall be liable for delay caused by events beyond its "
    "reasonable control, if notified in writing within 15 days.",
    "Arbitration. Disputes shall be settled under the Arbitration and Conciliation Act, 1996. "
    "The venue of arbitration shall be the city of the Buyer.",
    "Jurisdiction. Courts at the place of the Buyer's office shall have exclusive jurisdiction.",
    "Subcontracting. The Supplier shall not subcontract the work without the Buyer's prior "
    "written consent.",
    "Training. The Supplier shall train the Buyer's staff in operating the supplied systems "
    "at no extra cost.",
    "Spare parts. The Supplier shall ensure availability of spare parts for seven years from "
    "the date of supply.",
    "Integrity pact. Bidders shall sign the integrity pact in the prescribed format.",
    "Make in India. Purchase preference shall be given to Class-I local suppliers as per the "
    "Public Procurement (Preference to Make in India) Order.",
    "Correspondence. All notices shall be sent to the address of the Buyer given in the "
    "notice inviting tender.",
    "Amendments. The Buyer may amend the bid document before the bid end date by issuing a "
    "corrigendum, which shall be binding on all bidders.",
    "Price fall clause. If the Supplier sells the same goods at a lower price to any "
    "government buyer during the contract, the difference shall be refunded.",
    "Documentation. User manuals and warranty cards shall be supplied with every item.",
    "Site readiness. The Buyer shall make the sites ready for installation; delay in site "
    "readiness shall not count towards the delivery period.",
    "Data protection. The Supplier shall not copy or remove any data from the Buyer's "
    "systems during installation or maintenance.",
    "Acceptance. Goods shall be deemed accepted after successful installation and a joint "
    "inspection report signed by the consignee.",
]


class Book:
    """Writes long documents: numbered GCC filler around the pages that matter."""

    def __init__(self, d: Draft, kind: DocKind = "main") -> None:
        self.d = d
        self.kind = kind
        self.clause = 0

    def filler(self, pages: int) -> None:
        for _ in range(pages):
            p = self.d.page(self.kind)
            p.blocks.append(Block(type="heading", text="GENERAL CONDITIONS OF CONTRACT"))
            for _ in range(4):
                text = GCC[self.clause % len(GCC)]
                self.clause += 1
                p.blocks.append(Block(type="para", text=f"GCC {self.clause}. {text}"))

    def until(self, page: int) -> None:
        """Filler up to (not including) page number `page`."""
        self.filler(page - 1 - len(self.d.docs.get(self.kind, [])))


def nit(d: Draft, title: str, org: str, value: int | None, work: str) -> None:
    scope, _ = SCOPE[work]
    p = d.page("main")
    p.blocks += [
        Block(type="heading", text="NOTICE INVITING TENDER"),
        Block(type="para", text=f"{org} invites online bids for: {title}. Scope: {scope}"),
    ]
    if value:
        p.blocks.append(
            Block(type="para", text=f"Estimated cost of the work: {money(value, 'digits')}.")
        )
    p.blocks += [Block(type="para", text=t) for t in INSTRUCTIONS[:2]]


def heading(page: Page, text: str) -> None:
    page.blocks.append(Block(type="heading", text=text))


def clause(d: Draft, page: Page, number: str, c: Clause, kind: DocKind = "main") -> None:
    page.blocks.append(Block(type="para", text=f"{number} {c.text}"))
    d.add(kind, c, c.text)


def terms(d: Draft, number: int, harsh: list[str] = ()) -> None:  # type: ignore[assignment]
    p = d.page("main")
    heading(p, f"SECTION {number}: COMMERCIAL TERMS")
    for i, t in enumerate([*NORMAL_TERMS, *(HARSH[h] for h in harsh)], start=1):
        p.blocks.append(Block(type="para", text=f"{number}.{i} {t}"))


def label(kind: str, text: str, **params: Any) -> dict[str, Any]:
    return {"kind": kind, "text": text, **params}


# --- the ten tenders ---------------------------------------------------------------------


def t31() -> TenderLabel:
    w, d = Writer("T31"), Draft()
    nit(
        d,
        "CCTV surveillance for 70 bus stations",
        "Municipal Transport Undertaking",
        1 * CR,
        "cctv",
    )
    book = Book(d)
    book.until(9)
    p = d.page("main")
    heading(p, "SECTION 5: FINANCIAL STANDING OF THE BIDDER")
    clause(d, p, "5.1", w.turnover(60 * L))
    book.until(27)
    p = d.page("main")
    heading(p, "SECTION 11: TECHNICAL CAPABILITY")
    clause(d, p, "11.3", w.experience(2, 30 * L, 5, True, "CCTV surveillance systems", ["cctv"]))
    book.until(44)
    p = d.page("main")
    heading(p, "SECTION 14: DOCUMENTS TO BE UPLOADED")
    clause(d, p, "14.2", w.certificate(D.GST))
    clause(d, p, "14.5", w.certificate(D.ISO))
    terms(d, 15)
    book.filler(3)
    return finish(
        d, id="T31", suite="hard", title="CCTV surveillance for 70 bus stations",
        organization="Municipal Transport Undertaking", value=1 * CR, high_risk=False,
        tests="48 pages; criteria on pages 9, 27 and 44, more text than the context budget.",
    )  # fmt: skip


def t32() -> TenderLabel:
    w, d = Writer("T32"), Draft()
    nit(
        d, "Electrical works at 4 primary health centres", "Health Department", 40 * L, "electrical"
    )
    Book(d).filler(2)
    p = d.page("main", noisy=True)
    heading(p, "SECTION 4: ELIGIBILITY CRITERIA")
    clause(d, p, "4.1", w.turnover(30 * L))
    clause(
        d,
        p,
        "4.2",
        w.experience(1, 20 * L, 5, True, "electrical installation work", ["electrical"]),
    )
    clause(d, p, "4.3", w.certificate(D.GST))
    terms(d, 5)
    return finish(
        d, id="T32", suite="hard", title="Electrical works at 4 primary health centres",
        organization="Health Department", value=40 * L, high_risk=False,
        tests="Eligibility page is a poor scan: skewed and speckled.",
    )  # fmt: skip


def t33() -> TenderLabel:
    w, d = Writer("T33"), Draft()
    nit(d, "CCTV for a district headquarters town", "District Planning Committee", 1 * CR, "cctv")
    Book(d).filler(1)
    p = d.page("main")
    heading(p, "SECTION 3: ELIGIBILITY CRITERIA")
    clause(d, p, "3.1", w.turnover(50 * L))
    parts = [
        "(a) three similar works each of value not less than 40% of the estimated cost",
        "(b) two similar works each of value not less than 50% of the estimated cost",
        "(c) one similar work of value not less than 80% of the estimated cost",
    ]
    text = (
        "Experience: during the last five years the bidder must have completed, for Central or "
        f"State Government departments or PSUs, either {parts[0]}; or {parts[1]}; or {parts[2]}. "
        "Similar work means supply and installation of CCTV surveillance systems."
    )
    p.blocks.append(Block(type="para", text=f"3.2 {text}"))
    for part, n, share in zip(parts, (3, 2, 1), (40, 50, 80), strict=True):
        d.labels.append(
            label(
                "experience", f"{n} similar work(s) of at least {share}% of Rs. 1 Crore",
                document="main", page=d.at("main"), quote=part, alternative_group="experience",
                min_similar_projects=n, min_project_value_inr=share * L, experience_years=5,
                government_clients_only=True, work_kinds=["cctv"],
            )
        )  # fmt: skip
    clause(d, p, "3.3", w.certificate(D.GST))
    terms(d, 4)
    return finish(
        d, id="T33", suite="hard", title="CCTV for a district headquarters town",
        organization="District Planning Committee", value=1 * CR, high_risk=False,
        tests="Alternative experience rules as percentages of the estimated cost.",
    )  # fmt: skip


def t34() -> TenderLabel:
    w, d = Writer("T34"), Draft()
    nit(d, "Supply of 200 desktop computers", "Directorate of Health Services", 80 * L, "desktops")
    Book(d).filler(1)
    p = d.page("main")
    heading(p, "SECTION 3: ELIGIBILITY CRITERIA")
    clause(d, p, "3.1", w.turnover(50 * L))
    clause(
        d,
        p,
        "3.2",
        w.experience(1, 20 * L, 3, True, "supply of computer hardware", ["it_hardware"]),
    )
    oem_turnover = Clause(
        "The OEM of the offered desktops must have an average annual turnover of not less than "
        "Rs. 500 Crore in the last three financial years; the bidder shall upload the OEM's "
        "audited statement.",
        [label("other", "OEM (not bidder) turnover of Rs. 500 Crore")],
    )
    clause(d, p, "3.3", oem_turnover)
    clause(d, p, "3.4", w.oem())
    clause(d, p, "3.5", w.certificate(D.GST))
    terms(d, 4)
    return finish(
        d, id="T34", suite="hard", title="Supply of 200 desktop computers",
        organization="Directorate of Health Services", value=80 * L, high_risk=False,
        tests="Trap: a turnover criterion for the OEM, not the bidder.",
    )  # fmt: skip


def t35() -> TenderLabel:
    w, d = Writer("T35"), Draft()
    nit(
        d,
        "Campus network for an engineering college",
        "Government College of Engineering",
        1 * CR + 20 * L,
        "networking",
    )
    Book(d).filler(1)
    p = d.page("main")
    heading(p, "SECTION 4: ELIGIBILITY CRITERIA")
    mse = ["micro", "small"]
    t = w.turnover(1 * CR)
    t.labels[0]["waived_for"] = mse
    clause(d, p, "4.1", t)
    x = w.experience(2, 40 * L, 3, True, "networking or structured cabling", ["networking"])
    x.labels[0]["waived_for"] = mse
    clause(d, p, "4.2", x)
    relax = Clause(
        "Micro and Small Enterprises registered with Udyam are exempted from the turnover and "
        "prior experience criteria in clauses 4.1 and 4.2, on uploading a valid Udyam "
        "Registration Certificate.",
        [
            label(
                "certificate",
                "Udyam certificate, to claim the MSE exemption",
                doc_type="udyam",
                mandatory=False,
            )
        ],
    )
    clause(d, p, "4.3", relax)
    clause(d, p, "4.4", w.certificate(D.GST))
    terms(d, 5)
    return finish(
        d, id="T35", suite="hard", title="Campus network for an engineering college",
        organization="Government College of Engineering", value=1 * CR + 20 * L, high_risk=False,
        tests="Turnover and experience waived for Micro and Small Enterprises.",
    )  # fmt: skip


def t36() -> TenderLabel:
    w, d = Writer("T36"), Draft()
    nit(
        d, "Electrification of a district library", "Directorate of Libraries", 70 * L, "electrical"
    )
    Book(d).filler(1)
    p = d.page("main")
    heading(p, "SECTION 4: QUALIFYING REQUIREMENTS")
    p.blocks.append(Block(type="para", text="4.1 Financial criteria (amounts in Rs. Lakhs):"))
    rows = [
        ["S.No", "Criterion", "Minimum (Rs. in Lakhs)"],
        ["1", "Average annual turnover of the bidder in the last three financial years", "45"],
        ["2", "Net worth of the bidder as on 31.03.2025", "15"],
    ]
    p.blocks.append(Block(type="table", widths=[40, 323, 120], rows=rows))
    d.labels.append(
        label(
            "turnover",
            "Average annual turnover of at least Rs. 45 Lakhs over 3 years",
            document="main",
            page=d.at("main"),
            quote=rows[1][1],
            min_turnover_inr=45 * L,
            turnover_years=3,
        )
    )
    d.labels.append(label("net_worth", "Net worth of at least Rs. 15 Lakhs",
                          document="main", page=d.at("main"), quote=rows[2][1],
                          min_net_worth_inr=15 * L))  # fmt: skip
    subs = [
        "4.2 Similar work experience:",
        "(a) the bidder must have completed at least two similar works;",
        "(b) each work must be of value not less than Rs. 25 Lakhs;",
        "(c) similar work means electrical installation work executed for Central or State "
        "Government departments or PSUs within the last five years.",
    ]
    p.blocks += [Block(type="para", text=s) for s in subs]
    d.labels.append(
        label(
            "experience", "2 similar works of Rs. 25 Lakhs each in 5 years for government clients",
            document="main", page=d.at("main"), quote=subs[1], min_similar_projects=2,
            min_project_value_inr=25 * L, experience_years=5, government_clients_only=True,
            work_kinds=["electrical"],
        )
    )  # fmt: skip
    clause(d, p, "4.3", w.certificate(D.GST))
    terms(d, 5)
    return finish(
        d, id="T36", suite="hard", title="Electrification of a district library",
        organization="Directorate of Libraries", value=70 * L, high_risk=False,
        tests="Amounts in a 'Rs. in Lakhs' column; experience split over sub-clauses.",
    )  # fmt: skip


def t37() -> TenderLabel:
    w, d = Writer("T37"), Draft()
    nit(d, "CCTV at 30 police outposts", "Superintendent of Police, Raigad", 60 * L, "cctv")
    Book(d).filler(1)
    p = d.page("main")
    heading(p, "SECTION 3: PRE-QUALIFICATION CRITERIA")
    first = [
        w.turnover(50 * L),
        w.experience(1, 50 * L, 3, True, "CCTV surveillance", ["cctv"]),
        w.certificate(D.GST),
    ]
    d.criteria_table("main", p, first)
    terms(d, 4)
    old = d.labels[1]
    old["superseded"] = True
    c = d.page("corrigendum")
    heading(c, "CORRIGENDUM No. 1")
    amend = (
        "In the Pre-Qualification Criteria table, against S.No 2 (Similar work experience), the "
        "value 'Rs. 50 Lakhs' shall be read as 'Rs. 30 Lakhs'."
    )
    c.blocks += [
        Block(type="para", text="Reference: CCTV at 30 police outposts."),
        Block(type="para", text=f"1. {amend}"),
        Block(type="para", text="2. All other terms and conditions remain unchanged."),
    ]
    d.labels.append(
        {**old, "superseded": False, "document": "corrigendum", "page": 1, "quote": amend,
         "min_project_value_inr": 30 * L,
         "text": "1 similar order(s) of Rs. 30 Lakhs each in 3 years for government clients"}
    )  # fmt: skip
    return finish(
        d, id="T37", suite="hard", title="CCTV at 30 police outposts",
        organization="Superintendent of Police, Raigad", value=60 * L, high_risk=False,
        tests="Corrigendum changes one value inside the criteria table.",
    )  # fmt: skip


def t38() -> TenderLabel:
    w, d = Writer("T38"), Draft()
    nit(
        d,
        "UPS and electrical works at 12 sub-divisional offices",
        "Water Resources Department",
        50 * L,
        "ups",
    )
    book = Book(d)
    book.until(12)
    p = d.page("main")
    heading(p, "SECTION 6: ELIGIBILITY")
    p.blocks.append(
        Block(
            type="para",
            text="6.1 Bidders shall satisfy the qualification criteria at Annexure-II. Bids not meeting them will not be evaluated further.",
        )
    )
    book.filler(12)
    terms(d, 19, ["ld20"])
    book.filler(4)
    a = d.page("annexure")
    heading(a, "ANNEXURE-I: BID FORM")
    a.blocks.append(
        Block(
            type="para",
            text="The bidder shall submit the bid in the format below, signed by an authorised signatory.",
        )
    )
    a = d.page("annexure")
    heading(a, "ANNEXURE-II: QUALIFICATION CRITERIA")
    crit = [
        w.turnover(40 * L),
        w.experience(
            1,
            20 * L,
            3,
            False,
            "supply of UPS systems or electrical installation",
            ["ups", "electrical"],
        ),
        w.certificate(D.GST),
        w.certificate(D.AUDITED_FINANCIALS),
    ]
    d.criteria_table("annexure", a, crit)
    a = d.page("annexure")
    heading(a, "ANNEXURE-III: FORMAT FOR EXPERIENCE DETAILS")
    a.blocks.append(
        Block(
            type="para",
            text="List each completed work with client, order value, dates and completion certificate.",
        )
    )
    return finish(
        d, id="T38", suite="hard", title="UPS and electrical works at 12 sub-divisional offices",
        organization="Water Resources Department", value=50 * L, high_risk=True,
        tests="30 pages; criteria only by cross-reference to Annexure-II; 20% penalties.",
    )  # fmt: skip


def t39() -> TenderLabel:
    w, d = Writer("T39"), Draft()
    nit(d, "Desktops for 40 tehsil offices", "Revenue and Forest Department", 1 * CR, "desktops")
    book = Book(d)
    book.until(8)
    p = d.page("main")
    heading(p, "SECTION 8: ELIGIBILITY CRITERIA")
    clause(d, p, "8.1", w.turnover(1 * CR))
    clause(
        d,
        p,
        "8.2",
        w.experience(1, 20 * L, 3, True, "supply of computer hardware", ["it_hardware"]),
    )
    clause(d, p, "8.3", w.certificate(D.GST))
    book.filler(10)
    terms(d, 20)
    d.labels[0]["superseded"] = True
    c = d.page("corrigendum", noisy=True)
    heading(c, "CORRIGENDUM No. 1")
    new = w.turnover(70 * L, style="lakh")
    c.blocks += [
        Block(type="para", text="Reference: Desktops for 40 tehsil offices."),
        Block(type="para", text=f"1. Clause 8.1 is amended to read: {new.text}"),
        Block(type="para", text="2. All other terms and conditions remain unchanged."),
    ]
    d.add("corrigendum", new, new.text)
    return finish(
        d, id="T39", suite="hard", title="Desktops for 40 tehsil offices",
        organization="Revenue and Forest Department", value=1 * CR, high_risk=False,
        tests="20 pages; the corrigendum lowering turnover is a poor scan.",
    )  # fmt: skip


def t40() -> TenderLabel:
    w, d = Writer("T40"), Draft()
    nit(
        d,
        "Secure network for a state data repository",
        "Directorate of Economics and Statistics",
        75 * L,
        "networking",
    )
    Book(d).filler(1)
    p = d.page("main")
    heading(p, "SECTION 3: ELIGIBILITY CRITERIA")
    clause(d, p, "3.1", w.turnover(50 * L))
    clause(
        d,
        p,
        "3.2",
        w.experience(1, 30 * L, 7, False, "networking or structured cabling", ["networking"]),
    )
    isos = Clause(
        "The bidder must hold valid ISO 9001:2015 and ISO/IEC 27001:2022 certificates.",
        [
            label("certificate", "Valid ISO 9001:2015 certificate", doc_type="iso"),
            label("certificate", "Valid ISO/IEC 27001:2022 (information security) certificate", doc_type="other"),
        ],
    )  # fmt: skip
    clause(d, p, "3.3", isos)
    clause(d, p, "3.4", w.certificate(D.GST))
    terms(d, 4)
    return finish(
        d, id="T40", suite="hard", title="Secure network for a state data repository",
        organization="Directorate of Economics and Statistics", value=75 * L, high_risk=False,
        tests="Trap: ISO 27001 is not ISO 9001; seven-year experience window.",
    )  # fmt: skip


HARD: list[Callable[[], TenderLabel]] = [t31, t32, t33, t34, t35, t36, t37, t38, t39, t40]


def hard_tenders() -> list[TenderLabel]:
    return [make() for make in HARD]
