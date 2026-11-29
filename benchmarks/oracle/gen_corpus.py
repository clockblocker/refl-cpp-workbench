#!/usr/bin/env python3
"""Deterministic generator for the TableStructParser vs NamedTupleParser corpus.

Generates `generated_shapes.hpp` containing 65+ randomized and structured aggregate
shapes covering 1..64 fields, mixed case styles, wrappers (Optional, DefaultVal,
Rename, Skip, Flatten, ExtraFields, Validator, Description, Deprecated, Metadata),
containers, variants, move-only/non-trivial tracked types, and const members.

Fixed RNG seed ensures 100% reproducible results across runs and compilers.
"""

from __future__ import annotations

import pathlib
import random
from dataclasses import dataclass

SEED = 20261128

SNAKE_WORDS = [
    "user", "item", "price", "count", "total", "alpha", "beta", "gamma",
    "delta", "score", "index", "label", "token", "value", "state", "limit",
    "depth", "width", "height", "ratio", "order", "group", "entry", "chunk",
    "frame", "layer", "scope", "cache", "queue", "batch", "route", "event",
]

CAMEL_WORDS = [
    "userId", "firstName", "lastName", "maxRetryCount", "httpStatus",
    "isActive", "totalAmount", "createdAt", "updatedAt", "payloadSize",
    "cacheTTL", "apiKey", "traceID", "nodeIndex", "itemCount", "errorRate",
    "batchSize", "queueDepth", "bufferLen", "windowMs", "retryDelay",
    "serverHost", "clientPort", "authToken", "sessionKey", "metricName",
]


@dataclass
class FieldSpec:
    cpp_type: str
    name: str
    default_expr: str
    sample_expr: str
    default_constructible: bool = True
    copyable: bool = True
    has_extra_fields: bool = False
    has_const: bool = False


def make_field_name(rng: random.Random, idx: int, style: str) -> str:
    if style == "snake":
        w1 = SNAKE_WORDS[(idx * 7 + rng.randint(0, 31)) % len(SNAKE_WORDS)]
        w2 = SNAKE_WORDS[(idx * 13 + rng.randint(0, 31)) % len(SNAKE_WORDS)]
        return f"{w1}_{w2}_{idx}"
    if style == "camel":
        base = CAMEL_WORDS[idx % len(CAMEL_WORDS)]
        return f"{base}{idx}"
    if style == "mixed":
        if idx % 2 == 0:
            w1 = SNAKE_WORDS[idx % len(SNAKE_WORDS)]
            return f"{w1}_val_{idx}"
        base = CAMEL_WORDS[idx % len(CAMEL_WORDS)]
        return f"{base}V{idx}"
    return f"f_{idx}"


def pick_random_field(
    rng: random.Random,
    idx: int,
    style: str,
    allow_move_only: bool,
    allow_const: bool,
    allow_wrappers: bool,
    allow_nested: bool,
) -> FieldSpec:
    name = make_field_name(rng, idx, style)
    kinds = [
        "int",
        "double",
        "bool",
        "string",
        "opt_int",
        "opt_string",
        "vec_int",
        "vec_string",
        "map_int",
        "enum",
    ]
    if allow_nested:
        kinds.extend(["nested_small", "opt_nested", "vec_nested", "variant"])
    if allow_wrappers:
        kinds.extend([
            "rename_int",
            "rename_str",
            "default_int",
            "default_str",
            "skip_both",
            "skip_ser",
            "skip_deser",
            "validator_int",
            "validator_str",
            "desc_int",
            "deprecated_str",
        ])
    if allow_move_only:
        kinds.extend(["uptr_int", "tracked_dc"])
    if allow_const:
        kinds.extend(["const_int", "const_str"])

    kind = rng.choice(kinds)
    ival = rng.randint(-500, 5000)
    dval = round(rng.uniform(-100.0, 100.0), 2)
    bval = "true" if rng.randint(0, 1) else "false"
    sval = f'"str_{idx}_{rng.randint(10, 99)}"'

    if kind == "int":
        return FieldSpec("int", name, f"{ival}", f"{ival + 1}")
    if kind == "double":
        return FieldSpec("double", name, f"{dval}", f"{round(dval + 1.5, 2)}")
    if kind == "bool":
        return FieldSpec("bool", name, bval, "false" if bval == "true" else "true")
    if kind == "string":
        return FieldSpec("std::string", name, sval, f'"val_{idx}"')
    if kind == "opt_int":
        samp = f"std::optional<int>{{{ival}}}" if idx % 2 == 0 else "std::nullopt"
        return FieldSpec("std::optional<int>", name, "std::nullopt", samp)
    if kind == "opt_string":
        samp = f"std::optional<std::string>{{{sval}}}" if idx % 2 == 1 else "std::nullopt"
        return FieldSpec("std::optional<std::string>", name, "std::nullopt", samp)
    if kind == "vec_int":
        return FieldSpec("std::vector<int>", name, "{}", f"{{{idx}, {idx + 1}, {idx + 2}}}")
    if kind == "vec_string":
        return FieldSpec("std::vector<std::string>", name, "{}", f'{{"a{idx}", "b{idx}"}}')
    if kind == "map_int":
        return FieldSpec(
            "std::map<std::string, int>",
            name,
            "{}",
            f'{{{{"k{idx}", {idx + 10}}}}}',
        )
    if kind == "enum":
        ev = rng.choice(["Color::red", "Color::green", "Color::blue"])
        return FieldSpec("Color", name, "Color::red", ev)
    if kind == "nested_small":
        return FieldSpec(
            "SmallNested",
            name,
            "{}",
            f'SmallNested{{{idx}, "n_{idx}", std::nullopt}}',
        )
    if kind == "opt_nested":
        samp = (
            f'std::optional<SmallNested>{{SmallNested{{{idx}, "on_{idx}", {idx * 2}}}}}'
            if idx % 2 == 0
            else "std::nullopt"
        )
        return FieldSpec("std::optional<SmallNested>", name, "std::nullopt", samp)
    if kind == "vec_nested":
        return FieldSpec(
            "std::vector<SmallNested>",
            name,
            "{}",
            f'{{SmallNested{{{idx}, "vn_{idx}", {idx}}}}}',
        )
    if kind == "variant":
        samp = (
            f'std::variant<int, std::string>{{{idx + 7}}}'
            if idx % 2 == 0
            else f'std::variant<int, std::string>{{std::string("var_{idx}")}}'
        )
        return FieldSpec("std::variant<int, std::string>", name, "0", samp)
    if kind == "rename_int":
        return FieldSpec(f'rfl::Rename<"ren_i_{idx}", int>', name, f"{ival}", f"{ival + 3}")
    if kind == "rename_str":
        return FieldSpec(
            f'rfl::Rename<"RenStr{idx}", std::string>', name, sval, f'"rval_{idx}"'
        )
    if kind == "default_int":
        return FieldSpec("rfl::DefaultVal<int>", name, f"{ival}", f"{ival + 5}")
    if kind == "default_str":
        return FieldSpec("rfl::DefaultVal<std::string>", name, sval, f'"dval_{idx}"')
    if kind == "skip_both":
        return FieldSpec("rfl::Skip<int>", name, f"{ival}", f"{ival}")
    if kind == "skip_ser":
        return FieldSpec("rfl::SkipSerialization<int>", name, f"{ival}", f"{ival + 1}")
    if kind == "skip_deser":
        return FieldSpec("rfl::SkipDeserialization<int>", name, f"{ival}", f"{ival + 2}")
    if kind == "validator_int":
        pos_val = max(1, abs(ival) % 90 + 1)
        return FieldSpec(
            "PositiveInt",
            name,
            f"PositiveInt{{{pos_val}}}",
            f"PositiveInt{{{pos_val}}}",
        )
    if kind == "validator_str":
        return FieldSpec(
            "NonEmptyStr",
            name,
            f'NonEmptyStr{{"ok_{idx}"}}',
            f'NonEmptyStr{{"nonempty_{idx}"}}',
        )
    if kind == "desc_int":
        return FieldSpec(
            f'rfl::Description<"Field number {idx}", int>', name, f"{ival}", f"{ival + 2}"
        )
    if kind == "deprecated_str":
        return FieldSpec(
            f'rfl::Deprecated<"Old field {idx}", "Use v2", std::string>',
            name,
            sval,
            f'"dep_{idx}"',
        )
    if kind == "uptr_int":
        return FieldSpec(
            "std::unique_ptr<int>",
            name,
            "nullptr",
            f"std::make_unique<int>({idx + 42})",
            default_constructible=True,
            copyable=False,
        )
    if kind == "tracked_dc":
        return FieldSpec(
            "TrackedDC",
            name,
            f'TrackedDC{{"tdc_def_{idx}"}}',
            f'TrackedDC{{"tdc_{idx}"}}',
            default_constructible=True,
            copyable=False,
        )
    if kind == "const_int":
        return FieldSpec("const int", name, f"{ival}", f"{ival + 9}", has_const=True)
    if kind == "const_str":
        return FieldSpec(
            "const std::string", name, sval, f'"cstr_{idx}"', has_const=True
        )
    raise AssertionError(kind)


def generate_header() -> str:
    rng = random.Random(SEED)
    lines: list[str] = []
    lines.append("#ifndef WORKBENCH_ORACLE_GENERATED_SHAPES_HPP_")
    lines.append("#define WORKBENCH_ORACLE_GENERATED_SHAPES_HPP_")
    lines.append("")
    lines.append("// AUTO-GENERATED by benchmarks/oracle/gen_corpus.py (seed=20261128).")
    lines.append("// Do not edit by hand; re-run python3 benchmarks/oracle/gen_corpus.py.")
    lines.append("")
    lines.append("#include <cstdint>")
    lines.append("#include <map>")
    lines.append("#include <memory>")
    lines.append("#include <optional>")
    lines.append("#include <rfl.hpp>")
    lines.append("#include <string>")
    lines.append("#include <variant>")
    lines.append("#include <vector>")
    lines.append('#include "oracle_types.hpp"')
    lines.append("")
    lines.append("namespace wb_oracle::gen {")
    lines.append("")

    # Define 65 distinct shapes across sizes 1..64 and feature profiles.
    # Format: (name, n_fields, style, allow_move_only, allow_const, allow_wrappers, allow_nested, add_flatten, add_extra, add_metadata)
    recipes = [
        # Small shapes (1..7 fields) - linear scan path (<= 8)
        ("Rand1_Basic", 1, "snake", False, False, False, False, False, False, False),
        ("Rand1_Wrapper", 1, "camel", False, False, True, False, False, False, False),
        ("Rand1_MoveOnly", 1, "snake", True, False, False, False, False, False, False),
        ("Rand1_Const", 1, "snake", False, True, False, False, False, False, False),
        ("Rand2_Basic", 2, "snake", False, False, False, False, False, False, False),
        ("Rand2_Camel", 2, "camel", False, False, True, True, False, False, False),
        ("Rand2_MoveOnly", 2, "mixed", True, False, True, True, False, False, False),
        ("Rand2_Extra", 2, "snake", False, False, True, False, False, True, False),
        ("Rand3_Flatten", 3, "snake", False, False, True, True, True, False, False),
        ("Rand3_Metadata", 3, "snake", False, False, True, False, False, False, True),
        ("Rand4_ConstMix", 4, "mixed", False, True, True, True, False, False, False),
        ("Rand4_MoveExtra", 4, "snake", True, False, True, True, False, True, False),
        ("Rand5_Basic", 5, "snake", False, False, False, True, False, False, False),
        ("Rand5_CamelWrap", 5, "camel", False, False, True, True, False, False, True),
        ("Rand5_FlattenExtra", 5, "snake", False, False, True, True, True, True, False),
        ("Rand5_MoveOnly", 5, "mixed", True, False, True, True, False, False, False),
        ("Rand6_AllMix", 6, "mixed", True, True, True, True, False, False, True),
        ("Rand7_SnakeWrap", 7, "snake", False, False, True, True, True, False, False),
        # Boundary shapes: exactly 8 (linear scan) and 9 (binary search)
        ("Rand8_Boundary", 8, "snake", False, False, True, True, False, False, False),
        ("Rand8_BoundaryCamel", 8, "camel", False, False, True, True, False, True, True),
        ("Rand8_BoundaryMove", 8, "mixed", True, True, True, True, False, False, False),
        ("Rand9_BinSearch", 9, "snake", False, False, True, True, False, False, False),
        ("Rand9_BinSearchCamel", 9, "camel", False, False, True, True, True, False, True),
        ("Rand9_BinSearchExtra", 9, "mixed", True, False, True, True, False, True, False),
        # Medium shapes (10..20 fields)
        ("Rand10_Snake", 10, "snake", False, False, True, True, False, False, False),
        ("Rand10_Camel", 10, "camel", False, False, True, True, False, False, True),
        ("Rand12_Flatten", 12, "snake", False, False, True, True, True, False, False),
        ("Rand12_MoveConst", 12, "mixed", True, True, True, True, False, False, False),
        ("Rand14_Extra", 14, "snake", False, False, True, True, False, True, False),
        ("Rand16_Plain", 16, "snake", False, False, False, False, False, False, False),
        ("Rand16_Rich", 16, "mixed", False, False, True, True, False, False, True),
        ("Rand16_Flatten", 16, "snake", False, False, True, True, True, False, False),
        ("Rand16_Extra", 16, "camel", False, False, True, True, False, True, False),
        ("Rand16_MoveOnly", 16, "snake", True, False, True, True, False, False, False),
        ("Rand16_Const", 16, "snake", False, True, True, False, False, False, False),
        ("Rand18_Mixed", 18, "mixed", False, False, True, True, True, True, False),
        # Wider shapes (24..32 fields)
        ("Rand24_Snake", 24, "snake", False, False, True, True, False, False, False),
        ("Rand24_Camel", 24, "camel", False, False, True, True, False, False, True),
        ("Rand24_Flatten", 24, "mixed", False, False, True, True, True, False, False),
        ("Rand24_MoveOnly", 24, "snake", True, False, True, True, False, False, False),
        ("Rand32_Plain", 32, "snake", False, False, False, False, False, False, False),
        ("Rand32_Rich", 32, "mixed", False, False, True, True, False, False, True),
        ("Rand32_Flatten", 32, "snake", False, False, True, True, True, False, False),
        ("Rand32_Extra", 32, "camel", False, False, True, True, False, True, False),
        ("Rand32_MoveOnly", 32, "snake", True, False, True, True, False, False, False),
        ("Rand32_Const", 32, "snake", False, True, True, False, False, False, False),
        # Large shapes (48..64 fields)
        ("Rand48_Snake", 48, "snake", False, False, True, True, False, False, False),
        ("Rand48_Flatten", 48, "mixed", False, False, True, True, True, False, False),
        ("Rand64_Plain", 64, "snake", False, False, False, False, False, False, False),
        ("Rand64_Rich", 64, "mixed", False, False, True, True, False, False, True),
        ("Rand64_Flatten", 64, "snake", False, False, True, True, True, False, False),
        ("Rand64_Extra", 64, "camel", False, False, True, True, False, True, False),
        ("Rand64_MoveOnly", 64, "snake", True, False, True, True, False, False, False),
    ]

    # Add 12 more seeded random-size shapes (varying 2..20) to reach 65 generated shapes
    for k in range(12):
        n = rng.randint(2, 20)
        style = rng.choice(["snake", "camel", "mixed"])
        mo = (k % 3 == 0)
        co = (k % 4 == 0)
        wr = True
        ne = True
        fl = (k % 3 == 1)
        ex = (k % 4 == 2)
        md = (k % 5 == 0)
        recipes.append((f"RandSeeded_{k:02d}_N{n}", n, style, mo, co, wr, ne, fl, ex, md))

    struct_entries: list[tuple[str, bool, bool]] = []  # (name, has_extra, has_const)
    metadata_blocks: list[str] = []

    for (
        sname,
        n_fields,
        style,
        allow_mo,
        allow_const,
        allow_wrap,
        allow_nested,
        add_flatten,
        add_extra,
        add_metadata,
    ) in recipes:
        fields: list[FieldSpec] = []
        used_names: set[str] = set()
        for i in range(n_fields):
            f = pick_random_field(rng, i, style, allow_mo, allow_const, allow_wrap, allow_nested)
            while f.name in used_names:
                f.name += "_u"
            used_names.add(f.name)
            fields.append(f)

        lines.append(f"struct {sname} {{")
        for f in fields:
            lines.append(f"  {f.cpp_type} {f.name} = {f.default_expr};")
        if add_flatten:
            lines.append("  rfl::Flatten<FlatPart> flat_part = FlatPart{};")
        if add_extra:
            lines.append("  rfl::ExtraFields<rfl::Generic> extra_fields = {};")
        lines.append("};")
        lines.append("")

        # Sample factory
        lines.append(f"inline {sname} make_{sname}() {{")
        lines.append(f"  return {sname}{{")
        for f in fields:
            lines.append(f"      .{f.name} = {f.sample_expr},")
        if add_flatten:
            lines.append('      .flat_part = FlatPart{42, "flat_val"},')
        if add_extra:
            lines.append("      .extra_fields = {},")
        lines.append("  };")
        lines.append("}")
        lines.append("")

        has_const = any(f.has_const for f in fields)
        struct_entries.append((sname, add_extra, has_const))

        if add_metadata and fields:
            meta_f0 = fields[0].name
            meta_f_last = fields[-1].name
            # If field is rfl::Rename<"wire", T>, Metadata raw lookup matches wire name too.
            # Pick a non-renamed field if available, else fields[0].
            non_ren = [f.name for f in fields if "rfl::Rename" not in f.cpp_type]
            m0 = non_ren[0] if non_ren else meta_f0
            m1 = non_ren[-1] if len(non_ren) > 1 else meta_f_last
            mblock = [
                f"template <>",
                f"struct rfl::Metadata<wb_oracle::gen::{sname}> {{",
                f'  static constexpr std::string_view description = "Generated struct {sname}";',
                f"  static constexpr std::array<rfl::FieldMeta, 2> fields = {{{{",
                f'      {{.name = "{m0}", .description = "Primary field of {sname}"}},',
                f'      {{.name = "{m1}", .description = "Tail field of {sname}", .deprecation_message = "deprecated"}},',
                f"  }}}};",
                f"}};",
                "",
            ]
            metadata_blocks.extend(mblock)

    chunks = [
        ("small_a", 0, 18),
        ("small_b", 18, 36),
        ("w24", 36, 40),
        ("w32_a", 40, 43),
        ("w32_b", 43, 46),
        ("w48", 46, 48),
        ("w64_plain", 48, 49),
        ("w64_rich", 49, 50),
        ("w64_flatten", 50, 51),
        ("w64_extra", 51, 52),
        ("w64_moveonly", 52, 53),
        ("seeded", 53, len(struct_entries)),
    ]
    for cname, lo, hi in chunks:
        lines.append("template <class Fn>")
        lines.append(f"void for_each_generated_shape_{cname}(Fn&& fn) {{")
        for sname, has_extra, has_const in struct_entries[lo:hi]:
            ex_lit = "true" if has_extra else "false"
            co_lit = "true" if has_const else "false"
            lines.append(
                f'  fn.template operator()<{sname}, {ex_lit}, {co_lit}>("{sname}", make_{sname}());'
            )
        lines.append("}")
        lines.append("")

    lines.append("template <class Fn>")
    lines.append("void for_each_generated_shape_small(Fn&& fn) {")
    lines.append("  for_each_generated_shape_small_a(fn);")
    lines.append("  for_each_generated_shape_small_b(fn);")
    lines.append("}")
    lines.append("")
    lines.append("template <class Fn>")
    lines.append("void for_each_generated_shape_wide(Fn&& fn) {")
    lines.append("  for_each_generated_shape_w24(fn);")
    lines.append("  for_each_generated_shape_w32_a(fn);")
    lines.append("  for_each_generated_shape_w32_b(fn);")
    lines.append("  for_each_generated_shape_w48(fn);")
    lines.append("  for_each_generated_shape_w64_plain(fn);")
    lines.append("  for_each_generated_shape_w64_rich(fn);")
    lines.append("  for_each_generated_shape_w64_flatten(fn);")
    lines.append("  for_each_generated_shape_w64_extra(fn);")
    lines.append("  for_each_generated_shape_w64_moveonly(fn);")
    lines.append("  for_each_generated_shape_seeded(fn);")
    lines.append("}")
    lines.append("")
    lines.append("template <class Fn>")
    lines.append("void for_each_generated_shape(Fn&& fn) {")
    lines.append("  for_each_generated_shape_small(fn);")
    lines.append("  for_each_generated_shape_wide(fn);")
    lines.append("}")
    lines.append("")
    lines.append(f"inline constexpr std::size_t kGeneratedShapeCount = {len(struct_entries)};")
    lines.append("")
    lines.append("}  // namespace wb_oracle::gen")
    lines.append("")
    lines.extend(metadata_blocks)
    lines.append("#endif  // WORKBENCH_ORACLE_GENERATED_SHAPES_HPP_")
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    out_path = pathlib.Path(__file__).resolve().parent / "generated_shapes.hpp"
    content = generate_header()
    out_path.write_text(content, encoding="utf-8")
    print(f"Wrote {out_path} ({len(content)} bytes)")


if __name__ == "__main__":
    main()
