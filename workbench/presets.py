from __future__ import annotations

from dataclasses import dataclass

from .config import CorpusConfig, TargetConfig, select_targets


@dataclass(frozen=True)
class RunPreset:
    name: str
    aliases: tuple[str, ...]
    engine: str  # "ab" | "interleaved"
    summary: str
    targets: tuple[str, ...] = ()
    max_tier: int | None = None
    default_build_type: str = "Release"
    default_no_ccache: bool = False
    default_clean: bool = False
    interleaved_mode: str = "both"
    default_repeats: int = 3
    tu_patterns: tuple[str, ...] = ()
    control_tu: str | None = None


PRESETS: dict[str, RunPreset] = {
    "quick": RunPreset(
        name="quick",
        aliases=(),
        engine="ab",
        summary="Fast iteration check (~1-2 min): Tier 0 correctness, golden hash & quick compile/runtime A/B",
        targets=("synthetic", "reflect-cpp-self"),
        default_build_type="Release",
        default_no_ccache=False,
        default_clean=False,
    ),
    "bench": RunPreset(
        name="bench",
        aliases=(),
        engine="interleaved",
        summary="Mid-tier publishable signal (~10-15 min): N=3 interleaved compile+runtime medians & control-TU noise floor",
        targets=("synthetic", "reflect-cpp-bench-json"),
        default_build_type="Release",
        default_no_ccache=True,
        default_clean=False,
        interleaved_mode="both",
        default_repeats=3,
        tu_patterns=(
            "synthetic:compile_stress_large.cpp",
            "synthetic:compile_stress_wide.cpp",
            "synthetic:citm_bench.cpp",
        ),
        control_tu="synthetic:control_noop.cpp",
    ),
    "full": RunPreset(
        name="full",
        aliases=("battle",),
        engine="ab",
        summary="Full battle-test suite (~30-60 min): cold clean A/B across all platform-supported Tier 0-2 OSS consumers",
        max_tier=2,
        default_build_type="Release",
        default_no_ccache=True,
        default_clean=True,
    ),
}


def resolve_preset_targets(
    preset: RunPreset,
    corpus: CorpusConfig,
    platform: str,
    extra_targets: list[str] | None = None,
    include_unsupported: bool = False,
) -> list[TargetConfig]:
    """Resolve the ordered, deduplicated list of targets for a preset on this platform."""
    if preset.targets:
        requested = list(preset.targets)
        if extra_targets:
            for name in extra_targets:
                if name not in requested:
                    requested.append(name)
        return select_targets(
            corpus,
            platform=platform,
            names=requested,
            include_unsupported=include_unsupported,
        )

    selected = select_targets(
        corpus,
        platform=platform,
        max_tier=preset.max_tier if preset.max_tier is not None else 2,
        include_unsupported=include_unsupported,
    )
    if extra_targets:
        seen = {t.name for t in selected}
        extras = select_targets(
            corpus,
            platform=platform,
            names=[n for n in extra_targets if n not in seen],
            include_unsupported=include_unsupported,
        )
        selected.extend(extras)
    return selected
