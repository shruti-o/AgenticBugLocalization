from pydantic import BaseModel, Field
from typing import Literal

class Query(BaseModel):
    action: Literal['signals','search','value','transitions','rising_edges','falling_edges','unknown_values','constant','latency']
    file: str
    signal: str = ''
    start: int = 0
    end: int = 0
    pattern: str = ''

class Finding(BaseModel):
    observation: str
    reasoning: str
    evidence_ids: list[str] = Field(min_length=1)
    relation: Literal['SUPPORTING','CONTRADICTING','NEUTRAL','UNCERTAIN']
    specification_reference: str = ''

class Decision(BaseModel):
    queries: list[Query] = Field(default_factory=list,max_length=5)
    final: bool = False
    findings: list[Finding] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
