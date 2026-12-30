"""Wire format from the Angi JSON Lead Feed. Retain unknown keys in the original JSON."""
from typing import Annotated

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints, field_validator

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]
Identifier = Annotated[str, StringConstraints(min_length=1, max_length=128, pattern=r"^\S+$")]


class Address(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True)
    AddressFirstLine: Text
    AddressSecondLine: str = Field(default="", max_length=512)
    City: Text
    State: Text
    PostalCode: Text


class AngiLead(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True)
    FirstName: Text
    LastName: Text
    PhoneNumber: Text
    PostalAddress: Address
    Email: EmailStr
    Source: Text
    Description: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16000)]
    Category: Text
    Urgency: Text
    ALAccountId: Identifier
    CorrelationId: Identifier

    @field_validator("Email", mode="before")
    @classmethod
    def single_address(cls, value):
        if not isinstance(value, str) or any(c in value for c in "<>,;\r\n") or value != value.strip():
            raise ValueError("Expected one email address")
        return value
