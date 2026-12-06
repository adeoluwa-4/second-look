"""Mock Text provider (``TEXT_PROVIDER=mock``, MASTER_SPEC §9).

Runs on CPU with no model, so the backend, the app and the tests work without a GPU. The
parser is the rules parser (:mod:`.rules`, also the LLM fallback) and the composer is the
same template composer the real provider uses (:mod:`.compose`). Both must pass every row of
the tables in ``secondlook_shared/fixtures/text/`` (M1-TXT-01).
"""

from .compose import compose_answer
from .rules import parse_question

__all__ = ["compose_answer", "parse_question"]
