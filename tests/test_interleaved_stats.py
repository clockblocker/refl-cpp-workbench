from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from workbench.config import TargetConfig, load_corpus
from workbench.env import resolve_target_jobs
from workbench.inject import _fetchcontent_cache_args
from workbench.interleaved import (
    SurgicalTUSample,
    _entry_argv,
    build_interleaved_schedule,
    compute_control_noise_floor,
    compute_stats,
    format_interleaved_markdown,
    format_pct,
    load_compile_commands,
    parse_gnu_time_stats,
    parse_runtime_bench_output,
    parse_variant_specs,
    pct_delta,
    select_compile_entry,
    strip_ccache_and_retarget,
    summarize_runtime_metrics,
    summarize_surgical_tu,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestInterleavedStats(unittest.TestCase):
    def test_compute_stats_odd_and_even(self) -> None:
        odd = compute_stats([10.5, 10.0, 10.2])
        self.assertEqual(odd.n, 3)
        self.assertAlmostEqual(odd.median, 10.2, places=6)
        self.assertAlmostEqual(odd.min_val, 10.0, places=6)
        self.assertAlmostEqual(odd.max_val, 10.5, places=6)
        self.assertAlmostEqual(odd.spread_pct, ((10.5 - 10.0) / 10.2) * 100.0, places=6)

        even = compute_stats([4.0, 2.0, 6.0, 8.0])
        self.assertEqual(even.n, 4)
        self.assertAlmostEqual(even.median, 5.0, places=6)
        self.assertAlmostEqual(even.spread_pct, ((8.0 - 2.0) / 5.0) * 100.0, places=6)

        zero = compute_stats([0.0, 0.0, 0.0])
        self.assertEqual(zero.spread_pct, 0.0)

        with self.assertRaises(ValueError):
            compute_stats([])

    def test_pct_delta_and_format(self) -> None:
        self.assertIsNone(pct_delta(0.0, 5.0))
        self.assertEqual(format_pct(None), "—")
        d = pct_delta(100.0, 85.0)
        assert d is not None
        self.assertAlmostEqual(d, -15.0, places=6)
        self.assertEqual(format_pct(d), "-15.00%")
        self.assertEqual(format_pct(12.345), "+12.35%")

    def test_interleaved_schedule_strict_order(self) -> None:
        sched = build_interleaved_schedule(["A", "B", "C"], repeats=3)
        self.assertEqual(
            sched,
            [
                (0, "A"), (0, "B"), (0, "C"),
                (1, "A"), (1, "B"), (1, "C"),
                (2, "A"), (2, "B"), (2, "C"),
            ],
        )
        with self.assertRaises(ValueError):
            build_interleaved_schedule(["A", "B"], repeats=0)

    def test_parse_variant_specs(self) -> None:
        specs = parse_variant_specs(["A=main", "B=feat/linear", "C=/tmp/local"])
        self.assertEqual([(s.label, s.spec) for s in specs], [
            ("A", "main"),
            ("B", "feat/linear"),
            ("C", "/tmp/local"),
        ])

        auto = parse_variant_specs(["main", "feat/linear"])
        self.assertEqual([(s.label, s.spec) for s in auto], [("A", "main"), ("B", "feat/linear")])

        with self.assertRaises(ValueError):
            parse_variant_specs(["A=main"])
        with self.assertRaises(ValueError):
            parse_variant_specs(["A=main", "A=other"])
        with self.assertRaises(ValueError):
            parse_variant_specs(["bad label=main", "B=other"])

    def test_strip_ccache_and_retarget(self) -> None:
        cmd = [
            "/usr/bin/ccache",
            "/usr/bin/clang++-23",
            "-O3",
            "-MD",
            "-MT",
            "foo.o",
            "-MF",
            "foo.o.d",
            "-o",
            "CMakeFiles/app.dir/foo.cpp.o",
            "-c",
            "/src/foo.cpp",
        ]
        stripped = strip_ccache_and_retarget(cmd, Path("/tmp/out/foo.o"), depfile_path=None)
        self.assertEqual(stripped[0], "/usr/bin/clang++-23")
        self.assertNotIn("/usr/bin/ccache", stripped)
        self.assertNotIn("-MD", stripped)
        self.assertNotIn("-MF", stripped)
        self.assertNotIn("foo.o.d", stripped)
        idx = stripped.index("-o")
        self.assertEqual(stripped[idx + 1], "/tmp/out/foo.o")

        # sccache + inline -o and retargeted -MF
        cmd2 = ["sccache", "g++", "-O2", "-MFold.d", "-oold.o", "-c", "bar.cpp"]
        stripped2 = strip_ccache_and_retarget(cmd2, Path("/tmp/new.o"), depfile_path=Path("/tmp/new.d"))
        self.assertEqual(stripped2, ["g++", "-O2", "-MF/tmp/new.d", "-o/tmp/new.o", "-c", "bar.cpp"])

    def test_windows_compile_command_parsing_and_msvc_retarget(self) -> None:
        # Clang/MinGW Ninja entry on Windows with unquoted backslash paths
        clang_entry = {
            "command": (
                r"C:\Tools\sccache.EXE C:\Tools\llvm-mingw\bin\clang++.EXE "
                r"-IC:\src\include -O3 -o CMakeFiles\app.dir\foo.cpp.obj "
                r"-c C:\Users\O'Brien\proj\foo.cpp"
            ),
            "file": r"C:\Users\O'Brien\proj\foo.cpp",
        }
        argv_clang = _entry_argv(clang_entry, windows=True)
        self.assertEqual(argv_clang[0], r"C:\Tools\sccache.EXE")
        self.assertEqual(argv_clang[1], r"C:\Tools\llvm-mingw\bin\clang++.EXE")
        self.assertEqual(argv_clang[-1], r"C:\Users\O'Brien\proj\foo.cpp")
        stripped_clang = strip_ccache_and_retarget(argv_clang, Path("/tmp/isolated.o"))
        self.assertEqual(stripped_clang[0], r"C:\Tools\llvm-mingw\bin\clang++.EXE")
        self.assertEqual(stripped_clang[stripped_clang.index("-o") + 1], "/tmp/isolated.o")

        # MSVC cl.EXE entry with quoted path containing spaces, /Fo, /Fd, and escaped -D quotes
        msvc_entry = {
            "command": (
                r'"C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\cl.EXE" '
                r'/nologo /TP -DNAME=\"hello\" '
                r'/FoCMakeFiles\app.dir\foo.cpp.obj /FdCMakeFiles\app.dir\app.pdb '
                r'-c "C:\my proj\foo.cpp"'
            ),
            "file": r"C:\my proj\foo.cpp",
        }
        argv_msvc = _entry_argv(msvc_entry, windows=True)
        self.assertEqual(
            argv_msvc[0],
            r"C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\cl.EXE",
        )
        self.assertIn('-DNAME="hello"', argv_msvc)
        self.assertEqual(argv_msvc[-1], r"C:\my proj\foo.cpp")
        stripped_msvc = strip_ccache_and_retarget(argv_msvc, Path("/tmp/isolated.obj"))
        self.assertIn("/Fo/tmp/isolated.obj", stripped_msvc)
        self.assertIn("/Fd/tmp/isolated.pdb", stripped_msvc)
        self.assertNotIn("-o", stripped_msvc)

        # Missing compile_commands.json under Visual Studio generator gives actionable Ninja hint
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(FileNotFoundError) as cm:
                load_compile_commands(Path(td), generator="Visual Studio 17 2022")
            self.assertIn("Ninja", str(cm.exception))

    def test_parse_gnu_time_stats(self) -> None:
        sample_txt = (
            "\tCommand being timed: \"clang++ -c foo.cpp\"\n"
            "\tUser time (seconds): 12.34\n"
            "\tSystem time (seconds): 0.87\n"
            "\tPercent of CPU this job got: 99%\n"
            "\tMaximum resident set size (kbytes): 1048576\n"
        )
        parsed = parse_gnu_time_stats(sample_txt)
        self.assertEqual(parsed["peak_rss_kb"], 1048576)
        self.assertAlmostEqual(float(parsed["user_sec"]), 12.34, places=4)
        self.assertAlmostEqual(float(parsed["sys_sec"]), 0.87, places=4)

        bsd_sample = (
            "        3.45 real         2.90 user         0.41 sys\n"
            "          536870912  maximum resident set size\n"
        )
        parsed_bsd = parse_gnu_time_stats(bsd_sample)
        self.assertEqual(parsed_bsd["peak_rss_kb"], 524288)
        self.assertAlmostEqual(float(parsed_bsd["user_sec"]), 2.90, places=4)
        self.assertAlmostEqual(float(parsed_bsd["sys_sec"]), 0.41, places=4)

    def test_select_compile_entry(self) -> None:
        entries = [
            {"directory": "/b", "file": "/src/api/unix_socket_server.cpp", "output": "a.o", "command": "g++ -c a.cpp"},
            {"directory": "/b", "file": "/src/state/configTOML.cpp", "output": "b.o", "command": "g++ -c b.cpp"},
        ]
        self.assertEqual(
            select_compile_entry(entries, "configTOML.cpp")["output"],
            "b.o",
        )
        self.assertEqual(
            select_compile_entry(entries, "api/unix_socket")["output"],
            "a.o",
        )
        self.assertEqual(
            select_compile_entry(entries, r"config.*\.cpp$")["output"],
            "b.o",
        )
        with self.assertRaises(ValueError):
            select_compile_entry(entries, "nonexistent.cpp")

    def test_surgical_summary_noise_floor_and_markdown(self) -> None:
        order = ["A", "B", "C"]
        # Control TU: slight 1.0% within-variant spread and 0.5% cross-variant drift -> noise floor 1.0%
        ctrl_samples = {
            "A": [
                SurgicalTUSample(0, "A", 1.000, peak_rss_kb=102400, object_bytes=4096),
                SurgicalTUSample(1, "A", 0.995, peak_rss_kb=102400, object_bytes=4096),
                SurgicalTUSample(2, "A", 1.005, peak_rss_kb=102400, object_bytes=4096),
            ],
            "B": [
                SurgicalTUSample(0, "B", 1.005, peak_rss_kb=102400, object_bytes=4096),
                SurgicalTUSample(1, "B", 1.002, peak_rss_kb=102400, object_bytes=4096),
                SurgicalTUSample(2, "B", 1.008, peak_rss_kb=102400, object_bytes=4096),
            ],
            "C": [
                SurgicalTUSample(0, "C", 0.998, peak_rss_kb=102400, object_bytes=4096),
                SurgicalTUSample(1, "C", 1.000, peak_rss_kb=102400, object_bytes=4096),
                SurgicalTUSample(2, "C", 1.002, peak_rss_kb=102400, object_bytes=4096),
            ],
        }
        ctrl_summary = summarize_surgical_tu("yyjson.c", order, ctrl_samples)
        nf = compute_control_noise_floor(ctrl_summary, order)
        self.assertAlmostEqual(nf.max_variant_spread_pct, 1.0, places=4)
        self.assertAlmostEqual(nf.max_cross_variant_drift_pct, 0.5, places=4)
        self.assertAlmostEqual(nf.noise_floor_pct, 1.0, places=4)
        self.assertTrue(nf.rss_deterministic_all)
        self.assertTrue(nf.object_deterministic_all)

        # Target TU: A=10.0s, B=8.0s (-20% vs A, -20% vs prev), C=6.0s (-40% vs A, -25% vs B)
        tu_samples = {
            "A": [
                SurgicalTUSample(0, "A", 10.1, peak_rss_kb=2048000, object_bytes=200000),
                SurgicalTUSample(1, "A", 10.0, peak_rss_kb=2048000, object_bytes=200000),
                SurgicalTUSample(2, "A", 9.9, peak_rss_kb=2048000, object_bytes=200000),
            ],
            "B": [
                SurgicalTUSample(0, "B", 8.0, peak_rss_kb=1536000, object_bytes=150000),
                SurgicalTUSample(1, "B", 8.1, peak_rss_kb=1536000, object_bytes=150000),
                SurgicalTUSample(2, "B", 7.9, peak_rss_kb=1536000, object_bytes=150000),
            ],
            "C": [
                SurgicalTUSample(0, "C", 6.0, peak_rss_kb=1024000, object_bytes=100000),
                SurgicalTUSample(1, "C", 6.0, peak_rss_kb=1024000, object_bytes=100000),
                SurgicalTUSample(2, "C", 6.0, peak_rss_kb=1024000, object_bytes=100000),
            ],
        }
        tu_summary = summarize_surgical_tu("compile_stress_wide.cpp", order, tu_samples)
        tu_summary["target"] = "synthetic"

        self.assertAlmostEqual(tu_summary["variants"]["B"]["wall_delta_vs_first_pct"], -20.0, places=4)
        self.assertAlmostEqual(tu_summary["variants"]["B"]["wall_delta_vs_prev_pct"], -20.0, places=4)
        self.assertAlmostEqual(tu_summary["variants"]["C"]["wall_delta_vs_first_pct"], -40.0, places=4)
        self.assertAlmostEqual(tu_summary["variants"]["C"]["wall_delta_vs_prev_pct"], -25.0, places=4)
        self.assertAlmostEqual(tu_summary["variants"]["C"]["rss_delta_vs_first_pct"], -50.0, places=4)
        self.assertAlmostEqual(tu_summary["variants"]["C"]["object_delta_vs_first_pct"], -50.0, places=4)

        rt_summary = summarize_runtime_metrics(
            order,
            {
                "A": [{"citm_read_ms": 10.0}, {"citm_read_ms": 10.2}, {"citm_read_ms": 9.8}],
                "B": [{"citm_read_ms": 9.0}, {"citm_read_ms": 9.1}, {"citm_read_ms": 8.9}],
                "C": [{"citm_read_ms": 8.1}, {"citm_read_ms": 8.1}, {"citm_read_ms": 8.1}],
            },
        )
        self.assertAlmostEqual(rt_summary["citm_read_ms"]["C"]["delta_vs_first_pct"], -19.0, places=4)
        self.assertAlmostEqual(rt_summary["citm_read_ms"]["C"]["delta_vs_prev_pct"], -10.0, places=4)

        report = {
            "meta": {
                "platform": "linux",
                "compiler": "clang 23.1.6",
                "compiler_slug": "clangpp",
                "build_type": "Release",
                "mode": "both",
                "repeats": 3,
            },
            "variants": [
                {"label": "A", "spec": "main", "rev": "111111111111"},
                {"label": "B", "spec": "stage1", "rev": "222222222222"},
                {"label": "C", "spec": "stage2", "rev": "333333333333"},
            ],
            "control_tu": ctrl_summary,
            "noise_floor": {
                "tu": nf.tu,
                "max_variant_spread_pct": nf.max_variant_spread_pct,
                "max_cross_variant_drift_pct": nf.max_cross_variant_drift_pct,
                "noise_floor_pct": nf.noise_floor_pct,
                "rss_deterministic_all": nf.rss_deterministic_all,
                "object_deterministic_all": nf.object_deterministic_all,
            },
            "surgical_tus": [tu_summary],
            "runtime_benchmarks": {"synthetic": rt_summary},
            "golden_hashes": {"synthetic.citm_catalog_fnv1a": {"A": "deadbeef", "B": "deadbeef", "C": "deadbeef"}},
            "golden_mismatches": [],
            "errors": [],
        }
        md = format_interleaved_markdown(report)
        self.assertIn("Control-TU Noise Floor", md)
        self.assertIn("±1.00%", md)
        self.assertIn("compile_stress_wide.cpp", md)
        self.assertIn("-40.00%", md)
        self.assertIn("-25.00%", md)
        self.assertIn("synthetic.citm_read_ms", md)
        self.assertIn("-19.00%", md)
        self.assertIn("-10.00%", md)
        self.assertIn("Golden Hash Equivalence", md)

    def test_parse_runtime_bench_output_both_formats(self) -> None:
        wb_out = 'info\nWB_JSON:{"metrics":{"citm_read_ms":12.5},"golden":{"citm":"abcd"}}\n'
        m, g, errs = parse_runtime_bench_output(wb_out)
        self.assertEqual(errs, [])
        self.assertAlmostEqual(m["citm_read_ms"], 12.5)
        self.assertEqual(g["citm"], "abcd")

        gb_out = (
            '{"benchmarks":[{"name":"BM_canada_read","real_time":42.5,'
            '"time_unit":"ms","bytes_per_second":50000000.0}]}'
        )
        m2, g2, errs2 = parse_runtime_bench_output(gb_out)
        self.assertEqual(errs2, [])
        self.assertEqual(g2, {})
        self.assertAlmostEqual(m2["BM_canada_read.real_time_ms"], 42.5)
        self.assertAlmostEqual(m2["BM_canada_read.MB_s"], 50.0)


class TestAdaptiveJobsAndWolfCorpus(unittest.TestCase):
    def test_corpus_loads_wolf_and_recommended_jobs(self) -> None:
        corpus = load_corpus(REPO_ROOT)

        # Medium TUs -> recommended_jobs = 6
        for name in ("reflect-cpp-self", "reflect-cpp-bench-json", "fanuc-libs", "sqlgen", "wolf"):
            self.assertIn(name, corpus.targets)
            self.assertEqual(corpus.targets[name].recommended_jobs, 6, msg=name)

        # Heavy TUs -> recommended_jobs = 3 (4 for Release)
        for name in ("synthetic", "slang-server", "moqx"):
            self.assertIn(name, corpus.targets)
            t = corpus.targets[name]
            self.assertEqual(t.recommended_jobs, 3, msg=name)
            self.assertEqual(t.recommended_jobs_for_build_type("Release"), 4, msg=name)
            self.assertEqual(t.recommended_jobs_for_build_type("Debug"), 3, msg=name)

        # Wolf target specifics from #12 audit
        wolf = corpus.targets["wolf"]
        self.assertEqual(wolf.tier, 2)
        self.assertEqual(wolf.rev, "ac2461f68feda41fdc7a7c8e812b9ab4b80520b7")
        self.assertEqual(wolf.injection, "fetchcontent")
        self.assertEqual(wolf.fetchcontent_name, "REFLECT-CPP")
        self.assertEqual(wolf.build_targets, ["wolftests"])
        self.assertEqual(wolf.ctest_jobs, 1)
        self.assertIn("-DREFLECTCPP_TOML=ON", wolf.cmake_args)
        self.assertIn("-DREFLECTCPP_JSON=ON", wolf.cmake_args)
        self.assertIsNotNone(wolf.ctest_regex)
        assert wolf.ctest_regex is not None
        self.assertIn("Docker TOML", wolf.ctest_regex)
        self.assertNotIn("Lobbies APIs", wolf.ctest_regex)
        self.assertNotIn("Utils APIs", wolf.ctest_regex)

    def test_resolve_target_jobs_override_and_caps(self) -> None:
        corpus = load_corpus(REPO_ROOT)
        wolf = corpus.targets["wolf"]
        synthetic = corpus.targets["synthetic"]

        # Explicit --jobs N always overrides recommended_jobs
        self.assertEqual(resolve_target_jobs(wolf, 2, "Release", cpus=16, mem_gib=32.0), 2)
        self.assertEqual(resolve_target_jobs(synthetic, 8, "Debug", cpus=16, mem_gib=32.0), 8)

        # Adaptive auto jobs when requested_jobs is None
        self.assertEqual(resolve_target_jobs(wolf, None, "Release", cpus=16, mem_gib=16.0), 6)
        self.assertEqual(resolve_target_jobs(synthetic, None, "Release", cpus=16, mem_gib=16.0), 4)
        self.assertEqual(resolve_target_jobs(synthetic, None, "Debug", cpus=16, mem_gib=16.0), 3)

        # Caps cleanly on smaller CPU or tiny-RAM VMs, and scales up on large workstations
        self.assertEqual(resolve_target_jobs(wolf, None, "Release", cpus=4, mem_gib=16.0), 4)
        self.assertEqual(resolve_target_jobs(wolf, None, "Release", cpus=16, mem_gib=6.0), 2)
        self.assertEqual(resolve_target_jobs(wolf, None, "Release", cpus=16, mem_gib=64.0), 16)
        self.assertEqual(resolve_target_jobs(synthetic, None, "Debug", cpus=16, mem_gib=64.0), 12)

    def test_fetchcontent_cache_args(self) -> None:
        target = TargetConfig(
            name="wolf",
            tier=2,
            kind="git",
            platforms=["linux"],
            injection="fetchcontent",
            fetchcontent_name="REFLECT-CPP",
            boost_root_cache="boost-1.87",
        )
        with tempfile.TemporaryDirectory() as td:
            work_dir = Path(td)
            (work_dir / "caches" / "boost-1.87" / "lib" / "cmake").mkdir(parents=True)
            boost_src = work_dir / "caches" / "fetchcontent" / "wolf" / "boost-src"
            boost_src.mkdir(parents=True)
            (boost_src / "CMakeLists.txt").write_text("# boost\n", encoding="utf-8")
            # Ensure reflect-cpp-src in cache is NEVER allowed to shadow variant injection
            rfl_src = work_dir / "caches" / "fetchcontent" / "wolf" / "reflect-cpp-src"
            rfl_src.mkdir(parents=True)
            (rfl_src / "CMakeLists.txt").write_text("# ignored\n", encoding="utf-8")

            args = _fetchcontent_cache_args(target, work_dir, env={})
            self.assertTrue(any(a.startswith("-DBoost_ROOT=") for a in args), args)
            self.assertTrue(any(a.startswith("-DFETCHCONTENT_SOURCE_DIR_BOOST=") for a in args), args)
            self.assertFalse(
                any("REFLECT-CPP" in a for a in args),
                f"reflect-cpp must not be overridden by cache: {args}",
            )


if __name__ == "__main__":
    unittest.main()
