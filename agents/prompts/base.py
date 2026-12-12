"""A prompt and the schema of its answer, versioned together.

The output schema is part of the prompt's contract: changing a field name
changes what the model is asked to produce just as much as rewording the
instructions. So the fingerprint covers system text, user template, effort
and the JSON schema, and any change to them needs a new version.
"""

import hashlib
import json
from dataclasses import dataclass

from pydantic import BaseModel

from core.llm import PromptSpec


@dataclass(frozen=True)
class VersionedPrompt[T: BaseModel]:
    spec: PromptSpec
    output: type[T]

    @property
    def ref(self) -> str:
        return self.spec.ref

    def fingerprint(self) -> str:
        payload = {
            "system": self.spec.system,
            "user_template": self.spec.user_template,
            "effort": self.spec.effort,
            "max_tokens": self.spec.max_tokens,
            "schema": self.output.model_json_schema(),
        }
        blob = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
        return hashlib.sha256(blob).hexdigest()[:16]
