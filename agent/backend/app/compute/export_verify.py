"""Structural verification of exported native CAD files."""
from __future__ import annotations

import math
import re
import struct
from typing import Any


def verify_export_product(name: str, data: bytes) -> dict[str, Any]:
    """Inspect exported CAD bytes deterministically so callers get real non-empty proof."""
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    size = len(data)
    if ext == "bem":
        header = dict(line.split(b":", 1) for line in data[:512].splitlines()[1:] if b":" in line)
        try:
            sections = int(header[b"Num_Sections"])
            blades = int(header[b"Num_Blade"])
            diameter = float(header[b"Diameter"])
            normal = [float(value) for value in header[b"Normal"].split(b",")]
        except (KeyError, ValueError):
            return {"format": "bem", "valid_header": False, "size_bytes": size}
        valid = (
            data.startswith((b"...BEM Propeller...\n", b"...BEM Propeller...\r\n"))
            and sections >= 2 and blades >= 1 and math.isfinite(diameter) and diameter > 0
            and len(normal) == 3 and all(math.isfinite(value) for value in normal)
        )
        return {
            "format": "bem", "valid_header": valid, "size_bytes": size,
            **({"sections": sections, "blades": blades, "diameter": diameter, "normal": normal} if valid else {}),
        }
    if ext == "stl":
        head = data[:256].lstrip()
        if head.startswith(b"solid") and b"facet normal" in data[:8192]:
            triangles = len(re.findall(rb"\bfacet\s+normal\b", data))
            return {
                "format": "ascii_stl",
                "nonempty": size > 0 and triangles > 0,
                "triangle_count": triangles,
                "size_bytes": size,
            }
        if size >= 84:
            declared = struct.unpack("<I", data[80:84])[0]
            if 84 + declared * 50 == size:
                return {
                    "format": "binary_stl",
                    "nonempty": declared > 0,
                    "triangle_count": declared,
                    "size_bytes": size,
                }
        return {"format": "stl", "nonempty": size > 0, "size_bytes": size}
    if ext in {"stp", "step"}:
        head = data[:4096].lstrip()
        tail = data[-512:]
        valid = head.startswith(b"ISO-10303-21;") and b"END-ISO-10303-21;" in tail
        surfs = len(re.findall(rb"\bB_SPLINE_SURFACE_WITH_KNOTS\b", data))
        faces = len(re.findall(rb"\bADVANCED_FACE\b", data))
        return {
            "format": "step",
            "valid_header": valid,
            "nonempty": valid and (surfs > 0 or faces > 0),
            "surface_count": surfs,
            "face_count": faces,
            "size_bytes": size,
        }
    if ext in {"igs", "iges"}:
        lines = data.splitlines()
        valid = bool(lines) and b"S      1" in lines[0] and any(b"T      1" in ln for ln in lines[-5:])
        return {
            "format": "iges",
            "valid_header": valid,
            "nonempty": valid and size > 0,
            "line_count": len(lines),
            "size_bytes": size,
        }
    if ext == "obj":
        vertices = len(re.findall(rb"(?m)^v\s+", data))
        faces = len(re.findall(rb"(?m)^f\s+", data))
        return {
            "format": "obj",
            "nonempty": size > 0 and (vertices > 0 or faces > 0),
            "vertex_count": vertices,
            "face_count": faces,
            "size_bytes": size,
        }
    return {"format": ext or "binary", "nonempty": size > 0, "size_bytes": size}
