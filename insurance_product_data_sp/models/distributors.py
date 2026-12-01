from typing import Any

from sqlmodel import JSON, Column, Field, SQLModel


class DistributorTable(SQLModel, table=True):
    """SQLModel table for insurance distributors.

    Stores distributor data with indexed fields for efficient lookups.
    Full distributor details are stored in details_json.
    """

    __tablename__ = "distributors"

    distributor_key: str = Field(primary_key=True)
    name: str | None = Field(default=None, index=True)
    status: str | None = Field(default=None, index=True)
    province: str | None = Field(default=None, index=True)
    mediator_class: str | None = Field(default=None, index=True)
    details_json: dict[str, Any] = Field(sa_column=Column(JSON, nullable=False))
