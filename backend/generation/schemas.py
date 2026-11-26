"""What the LLM must return when it writes an answer (docs/ARCHITECTURE.md §6.5).

The LLM never types case names or law-report citations. It refers to cases by
short refs ("D2"), cites paragraphs by their marker inside that case, and quotes
the words it relies on. generation/verify.py then checks every citation against
the actual text before anything reaches the user.
"""

from typing import Literal

from pydantic import BaseModel, Field


class Citation(BaseModel):
    case_ref: str = Field(description='The case the paragraph belongs to, e.g. "D2".')
    para: str = Field(
        description='The paragraph marker inside that case, without brackets: "14" for [¶14], "P7" for [P7].'
    )
    quote: str = Field(description="8 to 30 words copied exactly from that paragraph.")


class Claim(BaseModel):
    text: str = Field(description="One statement in plain English.")
    citations: list[Citation] = Field(description="The paragraphs that support it. Empty only in next_steps.")


class Precedent(BaseModel):
    case_ref: str = Field(description='A case ref from the context, e.g. "D2".')
    how_decided: list[Claim] = Field(description="What the court decided and why, citing the court's own paragraphs.")
    why_relevant: list[Claim] = Field(description="How this case relates to the user's situation.")


class Answer(BaseModel):
    answerable: bool = Field(description="False if the cases don't really address the user's question.")
    issues: list[Claim] = Field(description="The legal issues the user's situation raises.")
    precedents: list[Precedent] = Field(description="0 to 5 of the most relevant cases.")
    analysis: list[Claim] = Field(description="How these cases apply to the user's situation.")
    next_steps: list[Claim] = Field(description="Practical next steps. May be uncited general guidance.")
    model_confidence: Literal["high", "medium", "low"]
