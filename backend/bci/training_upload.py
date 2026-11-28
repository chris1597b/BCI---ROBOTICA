"""Wire format for automatic uploads from the two browser training games."""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from .training_analysis import TrainingSample

def integer(low: int, high: int):
    return Annotated[int, Field(strict=True, ge=low, le=high)]

Raw = integer(-32768, 32767)
Quality = integer(0, 200)
ESense = integer(0, 100)
Bool = Annotated[bool, Field(strict=True)]

class Capture(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal[1]
    started_at: datetime
    outcome: Literal["complete", "partial"]

# Index is the position in the ordered array. Times are browser receipt times.
AttentionRow = tuple[integer(0, 2**53-1), datetime, Raw, Literal["rest","focus"], integer(1,6),
                     Quality | None, ESense | None, ESense | None, Bool, integer(0, 100) | None,
                     integer(0, 100) | None, Bool | None]

class AttentionCapture(Capture):
    kind: Literal["attention"]
    source: Literal["recording"]
    sample_rate: Annotated[float, Field(gt=90, le=4096)]
    rows: Annotated[list[AttentionRow], Field(min_length=1, max_length=150000)]

    def samples(self) -> list[TrainingSample]:
        result = []
        for i, (elapsed, _, raw, phase, cycle, quality, att, med, _, _, _, correct) in enumerate(self.rows):
            if result and elapsed < result[-1].elapsed_ms:
                raise ValueError("Las muestras deben conservar el orden de recepción.")
            result.append(TrainingSample(i, elapsed, raw, phase, cycle, quality, att, med, correct))
        return result

class BlinkTrial(BaseModel):
    number: integer(1,120)
    cue: Literal["SINGLE_BLINK","DOUBLE_BLINK","NATURAL_BLINK","REST"]
    prediction: Literal["SINGLE","DOUBLE","NONE","AMBIGUOUS","UNAVAILABLE"]
    confirmed: Bool
    started: integer(0, 2**53-1)
    signalOK: Bool
    nativeObserved: Bool
    threshold: integer(1,255)
    minInterval: integer(1,2999)
    maxInterval: integer(2,2999)
    pulses: Annotated[list[tuple[integer(0,2999),integer(1,255)]], Field(max_length=4096)]
    samples: Annotated[list[tuple[integer(0,2999),Raw,Quality | None]], Field(max_length=8192)]

class BlinkCapture(Capture):
    kind: Literal["blink"]
    source: Literal["recording","synthetic"]
    trials: Annotated[list[BlinkTrial], Field(min_length=1,max_length=120)]

    @model_validator(mode="after")
    def ordered_trials(self):
        if any(t.number != i for i,t in enumerate(self.trials,1)):
            raise ValueError("Orden de ensayos inválido.")
        if self.outcome == "complete" and len(self.trials) != 120:
            raise ValueError("La sesión completa requiere 120 ensayos.")
        return self

CAPTURE = TypeAdapter(Annotated[AttentionCapture | BlinkCapture, Field(discriminator="kind")])

