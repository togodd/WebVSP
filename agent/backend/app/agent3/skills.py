"""Thin compatibility facade for skill parsing, registry, and custom skill services."""
from __future__ import annotations

from .skill_custom import (
    _slug_name as _slug_name,
    create_inline_skill as create_inline_skill,
    delete_custom_skill as delete_custom_skill,
    read_skill_content as read_skill_content,
    read_skill_reference as read_skill_reference,
    set_custom_skill_enabled as set_custom_skill_enabled,
)
from .skill_parser import (
    ALLOWED_SUFFIXES as ALLOWED_SUFFIXES,
    FORBIDDEN_SUFFIXES as FORBIDDEN_SUFFIXES,
    KNOWN_PERMISSIONS as KNOWN_PERMISSIONS,
    MAX_DESCRIPTION_CHARS as MAX_DESCRIPTION_CHARS,
    MAX_INLINE_BODY_BYTES as MAX_INLINE_BODY_BYTES,
    NAME as NAME,
    SkillPolicyError as SkillPolicyError,
    build_skill_document as build_skill_document,
    list_references as list_references,
    list_scripts as list_scripts,
    load_reference as load_reference,
    model_sections as model_sections,
    parse_skill as parse_skill,
    validate_package as validate_package,
)
from .skill_registry import (
    diff as diff,
    enable as enable,
    ensure_builtin_skills as ensure_builtin_skills,
    install as install,
    list_skills as list_skills,
    load as load,
    revoke as revoke,
    trial as trial,
)
