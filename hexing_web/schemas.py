"""Request models for the workbench API."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

from nesting.validation import MAX_COUNT, MAX_DIM_MM

MAX_PRICE = 1_000_000.0
MAX_THICKNESS_MM = 10_000.0

Name = Annotated[str, Field(min_length=1, max_length=180)]
ShortText = Annotated[str, Field(max_length=120)]
LongText = Annotated[str, Field(max_length=4000)]
Dimension = Annotated[float, Field(le=MAX_DIM_MM)]
Offset = Annotated[float, Field(ge=-MAX_DIM_MM, le=MAX_DIM_MM)]
Thickness = Annotated[float, Field(ge=0, le=MAX_THICKNESS_MM)]
Price = Annotated[float, Field(ge=0, le=MAX_PRICE)]
Quantity = Annotated[StrictInt, Field(gt=0, le=MAX_COUNT)]
Angles = Annotated[list[StrictInt], Field(min_length=1, max_length=360)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)

    def values(self):
        return self.model_dump(exclude_none=True, by_alias=True)


class Stock(Input):
    name: Name | None = None
    notes: LongText | None = None
    material: ShortText | None = None
    thickness_mm: Thickness | None = None
    unit_price_m2: Price | None = None
    width: Dimension | None = None
    height: Dimension | None = None
    sheets: Quantity | None = None
    gap: Dimension | None = None
    margin: Dimension | None = None
    allow_hole_nesting: bool | None = None


class ProjectFields(Stock):
    code: ShortText | None = None
    preset_id: str | None = None


class PartFields(Input):
    kind: Literal["rect", "l_shape", "frame"]
    name: Name = "标准件"
    width: Dimension
    height: Dimension
    qty: Quantity = 1
    angles: Angles = [0, 90, 180, 270]
    hole_margin: Dimension | None = None
    arm_width: Dimension | None = None
    arm_height: Dimension | None = None


class Batch(Input):
    uids: list[str] = Field(min_length=1)
    qty: Quantity | None = None
    quantities: dict[str, Quantity] | None = None
    angles: Angles | None = None
    name: Name | None = None

    @model_validator(mode="after")
    def check_quantities(self):
        if self.quantities is not None:
            if self.qty is not None:
                raise ValueError("统一数量与逐件数量只能选一种。")
            if self.quantities.keys() != set(self.uids):
                raise ValueError("数量清单与选中的零件不一致。")
        return self


class Move(Input):
    uid: str
    copy_index: StrictInt = Field(alias="copy")
    x: Offset | None = None
    y: Offset | None = None
    dx: Offset | None = None
    dy: Offset | None = None
    angle: StrictInt | None = None
    sheet: StrictInt | None = None
    lock_after: bool | None = None
    snap: bool = False
    snap_radius: float | None = Field(None, gt=0, le=200)


class Lock(Input):
    action: Literal["toggle", "lock", "unlock", "clear", "lock_all"]
    uid: str | None = None
    copy_index: StrictInt | None = Field(None, alias="copy")


class Solve(Input):
    use_locks: bool = True
    allow_hole_nesting: bool | None = None
    free_angle_step: Literal[15, 30, 45] | None = None
    label: str = Field("", max_length=180)


class Review(Input):
    review_status: Literal["approved", "rejected", "unreviewed"]
    review_note: LongText | None = None


class Export(Input):
    format: Literal["pdf", "svg", "dxf", "csv", "nest", "bundle"]
    plan_id: str | None = None
    partial: bool = False
