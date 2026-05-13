"""Pydantic schemas for mapping files.

The on-disk JSON layout matches Stage 1 (Excel2db) byte-for-byte so a bundle
exported from Stage 1 lands here unchanged. See ``mapping_loader`` for how
templates are paired with their canonical column list.
"""

from typing import List

from pydantic import BaseModel


class FieldModel(BaseModel):
    field_code: str
    field_name: str
    field_name_cell: str = ""
    sheet: str
    cell: str
    value_type: str  # "string" | "number" | "date"
    allow_empty: bool = True
    active: bool = True
    raw_cell_value: bool = False
    description: str = ""
    ai_prompt: str = ""  # ignored by Stage 2 — kept for forward-compat with Stage 1 files


class TemplateModel(BaseModel):
    template_code: str
    template_version: str
    description: str = ""
    is_default: bool = False
    test_file_path: str = ""
    version_cell_sheet: str = ""
    version_cell: str = ""
    model_version: str = ""
    fields: List[FieldModel] = []


class CanonicalModel(BaseModel):
    """Canonical column set shared by every template_version of a template_code.

    Defines the column order of the consolidated CSV header.
    """

    model_code: str
    field_codes: List[str] = []
