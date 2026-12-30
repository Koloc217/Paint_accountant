"""Request/response models for the REST API."""

from __future__ import annotations

from typing import Literal

import re

from pydantic import BaseModel, Field, field_validator, model_validator

from .textclean import clean_text

_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def normalize_hex(value: str | None) -> str | None:
    """'abc', '#ABC', 'aabbcc' -> '#aabbcc'. Empty string -> None."""
    if value is None:
        return None
    value = value.strip()
    if not value:
        return None
    match = _HEX_RE.match(value)
    if not match:
        raise ValueError("hex must look like #rrggbb or #rgb")
    digits = match.group(1).lower()
    if len(digits) == 3:
        digits = "".join(ch * 2 for ch in digits)
    return f"#{digits}"


def _strip_or_none(value: str | None) -> str | None:
    if value is None:
        return None
    value = clean_text(value)
    return value or None


def _clean_required(value: str) -> str:
    """A name: tidied, and it must still have something in it."""
    value = clean_text(value)
    if not value:
        raise ValueError("must not be empty")
    return value


def _clean_optional(value: str | None) -> str | None:
    """A name in a PATCH: null means "not sent"; a sent one must not be blank."""
    return None if value is None else _clean_required(value)


def _clean_names(value: dict | None) -> dict | None:
    return None if value is None else {lang: clean_text(name) for lang, name in value.items()}


# names of a tag or a storage per interface language
Names = dict[Literal["ru", "en"], str]


# ---------- storages ----------

class StorageIn(BaseModel):
    """The name goes to every interface language; "names" can give some of them differently."""

    name: str = Field(min_length=1, max_length=100)
    names: Names | None = None
    nfc_tag: str | None = Field(default=None, max_length=100, description="a note about the label, for yourself")
    at_hand: bool = False
    is_default: bool = False
    copies_storage_id: int | None = None

    _strip = field_validator("nfc_tag")(_strip_or_none)
    _name = field_validator("name", mode="before")(_clean_required)
    _names = field_validator("names", mode="before")(_clean_names)


class StoragePatch(BaseModel):
    """Only sent fields change. is_default=true makes this the default storage
    (the previous default stops being one). copies_storage_id=null turns the copies rule off.
    name + lang renames the storage in that language; name alone — in every language."""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    lang: Literal["ru", "en"] | None = None
    names: Names | None = None
    nfc_tag: str | None = Field(default=None, max_length=100)
    at_hand: bool | None = None
    is_default: bool | None = None
    copies_storage_id: int | None = None

    _strip = field_validator("nfc_tag")(_strip_or_none)
    _name = field_validator("name", mode="before")(_clean_optional)
    _names = field_validator("names", mode="before")(_clean_names)


class StorageName(BaseModel):
    id: int
    name: str
    names: dict[str, str] = {}


class Storage(BaseModel):
    id: int
    name: str = Field(description="the Russian name; all of them are in names")
    names: dict[str, str] = {}
    nfc_tag: str | None
    at_hand: bool
    is_default: bool = False
    copies_storage: StorageName | None = None
    paint_count: int = 0
    pot_count: int = 0


# ---------- tags ----------

class TagIn(BaseModel):
    """The name goes to every interface language; "names" can give some of them differently."""

    name: str = Field(min_length=1, max_length=50)
    names: Names | None = None
    color: str = "#888888"

    _name = field_validator("name", mode="before")(_clean_required)
    _names = field_validator("names", mode="before")(_clean_names)

    @field_validator("color")
    @classmethod
    def _color(cls, v: str) -> str:
        return normalize_hex(v) or "#888888"


class TagPatch(BaseModel):
    """name + lang renames the tag in that language; name alone — in every language."""

    name: str | None = Field(default=None, min_length=1, max_length=50)
    lang: Literal["ru", "en"] | None = None
    names: Names | None = None
    color: str | None = None

    _name = field_validator("name", mode="before")(_clean_optional)
    _names = field_validator("names", mode="before")(_clean_names)

    @field_validator("color")
    @classmethod
    def _color(cls, v: str | None) -> str | None:
        return normalize_hex(v)


class Tag(BaseModel):
    id: int
    name: str = Field(description="the Russian name; all of them are in names")
    names: dict[str, str] = {}
    color: str
    keywords: list[str] = []
    paint_count: int = 0


# ---------- manufacturers ----------

class ManufacturerIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)

    _name = field_validator("name", mode="before")(_clean_required)


class SeriesIn(ManufacturerIn):
    manufacturer_id: int


class Manufacturer(BaseModel):
    id: int
    name: str
    paint_count: int = 0


class PaintIn(BaseModel):
    """Give the manufacturer either by id (from /api/manufacturers) or by name;
    an unknown name is added to the manufacturer list."""

    name: str = Field(min_length=1, max_length=200)
    series_id: int | None = None
    manufacturer_id: int | None = None
    manufacturer: str | None = Field(default=None, max_length=100)
    code: str | None = Field(default=None, max_length=50)
    barcode: str | None = Field(default=None, max_length=100)
    hex: str | None = None
    quantity: int = Field(default=1, ge=0, le=1000)
    storage_id: int | None = Field(
        default=None,
        description="leave out to use the default storage; give an id to put the pots there; null = without a storage",
    )
    allow_duplicate: bool = Field(False, description="allow several pots of this paint in an 'at hand' storage")
    tag_ids: list[int] = []

    _name = field_validator("name", mode="before")(_clean_required)
    _maker = field_validator("manufacturer", mode="before")(clean_text)
    _strip_code = field_validator("code", "barcode")(_strip_or_none)
    _hex = field_validator("hex")(normalize_hex)

    @model_validator(mode="after")
    def _need_manufacturer(self) -> "PaintIn":
        if self.manufacturer_id is None and not (self.manufacturer or "").strip():
            raise ValueError("give manufacturer_id or manufacturer")
        return self


class PaintPatch(BaseModel):
    """Only the fields that are sent get changed. Send null to clear an optional field."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    series_id: int | None = None
    manufacturer_id: int | None = None
    manufacturer: str | None = Field(default=None, min_length=1, max_length=100)
    code: str | None = Field(default=None, max_length=50)
    barcode: str | None = Field(default=None, max_length=100)
    hex: str | None = None
    tag_ids: list[int] | None = None

    _name = field_validator("name", mode="before")(_clean_optional)
    _maker = field_validator("manufacturer", mode="before")(_clean_optional)
    _strip_code = field_validator("code", "barcode")(_strip_or_none)
    _hex = field_validator("hex")(normalize_hex)


class StorageRef(BaseModel):
    id: int
    name: str
    names: dict[str, str] = {}
    at_hand: bool
    is_default: bool = False


class Location(BaseModel):
    storage: StorageRef | None  # null = without a storage
    quantity: int


class TagRef(BaseModel):
    id: int
    name: str
    names: dict[str, str] = {}
    color: str


class Paint(BaseModel):
    id: int
    uuid: str = Field(description="permanent id for links from other apps; never changes")
    name: str
    manufacturer: str
    series: str | None = None
    series_id: int | None = None
    manufacturer_id: int
    code: str | None
    barcode: str | None
    hex: str | None
    quantity: int = Field(description="pots in all storages")
    locations: list[Location]
    tags: list[TagRef]
    created_at: str
    updated_at: str


class PaintCreated(Paint):
    notice: dict | None = Field(None, description="where the pots went, and storages already holding this paint")


# ---------- pots ----------

class PotsIn(BaseModel):
    count: int = Field(default=1, ge=1, le=100)
    storage_id: int | None = Field(
        default=None,
        description="leave out: adding goes to the default storage, removing takes from 'at hand' first; "
        "give an id (or null = without storage) to use that one",
    )
    allow_duplicate: bool = Field(
        False, description="adding: allow a second pot of this paint in an 'at hand' storage (else 409 duplicate_at_hand)"
    )


class MergeIn(BaseModel):
    from_id: int = Field(description="the duplicate: its pots and tags move to this paint, then it is deleted")
    barcode: Literal["keep", "from"] = Field("keep", description="which barcode stays on the merged paint")


class MoveIn(BaseModel):
    from_storage_id: int | None
    to_storage_id: int | None
    count: int = Field(default=1, ge=1, le=100)


class BulkIn(BaseModel):
    paint_ids: list[int] = Field(..., min_length=1, max_length=1000)
    action: Literal["move", "add_tags", "remove_tags"]
    to_storage_id: int | None = Field(default=None, description="move: target storage, null = without storage")
    from_storage_id: int | None = Field(
        default=None, description="move: leave out to take pots from every storage; give an id (or null) to take only from there"
    )
    tag_ids: list[int] = Field(default_factory=list, max_length=100, description="add_tags / remove_tags")


class BulkResult(BaseModel):
    changed: int = Field(..., description="how many of the paints really changed")
    paints: list[Paint]


class PotsResult(BaseModel):
    paint: Paint
    notice: dict


class PasswordIn(BaseModel):
    password: str = Field(..., min_length=1, max_length=200)


class NewPasswordIn(BaseModel):
    password: str = Field(..., min_length=4, max_length=200, description="at least 4 characters")
    current: str | None = Field(None, max_length=200,
                                description="the password in use now — needed to change it, not to turn sign-in on")


class LanguageIn(BaseModel):
    language: Literal["auto", "ru", "en"] = Field(..., description="auto = the browser's language")


class LookupSettingIn(BaseModel):
    """Only the parts given are changed; an empty string clears a route."""

    enabled: bool | None = Field(None, description="online barcode lookup (UPCitemdb) on or off")
    proxy: str | None = Field(None, max_length=300, description="socks5://host:port, socks5h://…, http://…")
    interface: str | None = Field(None, max_length=100, description="network interface or local address")


class RouteIn(BaseModel):
    """A route to try. Left out, the saved one is checked."""

    proxy: str | None = Field(None, max_length=300)
    interface: str | None = Field(None, max_length=100)
