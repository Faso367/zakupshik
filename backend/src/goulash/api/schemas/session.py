from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from goulash.application.session import MAX_PASSWORD_LENGTH


class SignIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9_.-]+$")
    password: SecretStr = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH, json_schema_extra={"writeOnly": True})


class BuyerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    display_name: str


class SessionResponse(BaseModel):
    buyer: BuyerResponse | None
    csrf_token: str
