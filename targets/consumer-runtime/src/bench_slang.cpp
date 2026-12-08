#include "bench_common.hpp"

#include "Config.h"
#include "LspTypes.h"

#include <rfl/Generic.hpp>
#include <rfl/json.hpp>

#include <stdexcept>
#include <string>
#include <vector>

// Lightweight out-of-line URI ctor matching slang-server/include/lsp/URI.h without uriparser.
URI::URI(const std::string& input) : underlying_(input), fsPath_(input) {}

namespace wb_consumer {
namespace {

// Exact ServerCapabilities payload constructed by hudson-trading/slang-server SlangServer.cpp:257
lsp::InitializeResult make_slang_initialize_result() {
    return lsp::InitializeResult{
        .capabilities =
            lsp::ServerCapabilities{
                .positionEncoding = std::optional<lsp::PositionEncodingKind>("utf-8"),
                .textDocumentSync =
                    lsp::TextDocumentSyncOptions{
                        .openClose = true,
                        .change = lsp::TextDocumentSyncKind::Incremental,
                        .save = lsp::SaveOptions{.includeText = true},
                    },
                .completionProvider =
                    lsp::CompletionOptions{
                        .triggerCharacters = std::vector<std::string>{".", ":", "`", "$", "/"},
                        .resolveProvider = true,
                        .completionItem =
                            lsp::ServerCompletionItemOptions{.labelDetailsSupport = true},
                    },
                .hoverProvider = true,
                .definitionProvider = true,
                .referencesProvider = true,
                .documentHighlightProvider = true,
                .documentSymbolProvider = true,
                .codeActionProvider = true,
                .codeLensProvider = lsp::CodeLensOptions{.resolveProvider = false},
                .documentLinkProvider =
                    lsp::DocumentLinkOptions{.resolveProvider = false, .workDoneProgress = false},
                .workspaceSymbolProvider = true,
                .renameProvider = true,
                .executeCommandProvider =
                    lsp::ExecuteCommandOptions{
                        .commands = std::vector<std::string>{
                            "slang.setTopLevel",
                            "slang.expandMacro",
                            "slang.addDefine",
                            "slang.openWaveform",
                        },
                    },
                .callHierarchyProvider = true,
                .inlayHintProvider = lsp::InlayHintOptions{.resolveProvider = false},
            },
        .serverInfo = lsp::ServerInfo{.name = "slang-server", .version = "0.2.0"},
    };
}

// Realistic SystemVerilog IDE completion list (128 items) using verbatim lsp::CompletionList
lsp::CompletionList make_slang_completion_list() {
    lsp::CompletionList list{.isIncomplete = false, .items = {}};
    list.items.reserve(128);
    for (int i = 0; i < 128; ++i) {
        lsp::CompletionItem item{};
        item.label = "axi_channel_" + std::to_string(i);
        item.kind = (i % 4 == 0)   ? lsp::CompletionItemKind::Module
                    : (i % 4 == 1) ? lsp::CompletionItemKind::Interface
                    : (i % 4 == 2) ? lsp::CompletionItemKind::Field
                                   : lsp::CompletionItemKind::Variable;
        item.detail = "logic [63:0] axi_channel_" + std::to_string(i);
        if (i % 2 == 0) {
            item.documentation = lsp::MarkupContent{
                .kind = "markdown",
                .value = "```systemverilog\nlogic [63:0] axi_channel_" + std::to_string(i) +
                         ";\n```\nAXI4-Stream bus signal.",
            };
        } else {
            item.documentation = "Signal port " + std::to_string(i);
        }
        item.sortText = std::to_string(1000 + i);
        list.items.push_back(std::move(item));
    }
    return list;
}

// Realistic SystemVerilog module outline (nested DocumentSymbols) using verbatim lsp::DocumentSymbol
std::vector<lsp::DocumentSymbol> make_slang_document_symbols() {
    std::vector<lsp::DocumentSymbol> modules;
    modules.reserve(8);
    for (int m = 0; m < 8; ++m) {
        std::vector<lsp::DocumentSymbol> children;
        children.reserve(16);
        for (int s = 0; s < 16; ++s) {
            const uint32_t line = static_cast<uint32_t>(m * 40 + s * 2 + 1);
            lsp::Range rng{
                .start = lsp::Position{.line = line, .character = 4},
                .end = lsp::Position{.line = line, .character = 36},
            };
            children.push_back(lsp::DocumentSymbol{
                .name = "reg_bank_" + std::to_string(m) + "_" + std::to_string(s),
                .detail = "logic [31:0]",
                .kind = (s % 3 == 0) ? lsp::SymbolKind::Property : lsp::SymbolKind::Field,
                .range = rng,
                .selectionRange = rng,
            });
        }
        lsp::Range mod_rng{
            .start = lsp::Position{.line = static_cast<uint32_t>(m * 40), .character = 0},
            .end = lsp::Position{.line = static_cast<uint32_t>((m + 1) * 40 - 1), .character = 9},
        };
        modules.push_back(lsp::DocumentSymbol{
            .name = "pcie_dma_engine_" + std::to_string(m),
            .detail = "module",
            .kind = lsp::SymbolKind::Module,
            .range = mod_rng,
            .selectionRange = mod_rng,
            .children = std::move(children),
        });
    }
    return modules;
}

const char* kSlangConfigJson = R"json({
  "env": {
    "RTL_ROOT": "/workspace/rtl",
    "IP_LIB": "/workspace/ip",
    "SIM_DEFINES": "SYNTHESIS=0"
  },
  "flags": "-I${RTL_ROOT}/include -DASSERT_ON --timescale 1ns/1ps",
  "incdirs": ["${RTL_ROOT}/common", "${RTL_ROOT}/axi", "${IP_LIB}/serdes"],
  "maxFileSize": 4194304,
  "index": [
    {"dirs": ["${RTL_ROOT}/core", "${RTL_ROOT}/mem"], "excludeDirs": ["./build", "./sim"]},
    {"dirs": ["${IP_LIB}/pcie"]}
  ],
  "indexingThreads": 8,
  "build": "builds/top.f",
  "buildRelativePaths": true,
  "hovers": {"docCommentFormat": "markdown"},
  "inlayHints": {
    "portTypes": true,
    "assignmentPatternTypes": true,
    "activeParameterValues": true,
    "orderedInstanceNames": true,
    "wildcardNames": false,
    "funcArgNames": 2,
    "macroArgNames": 1
  },
  "builds": [
    {"name": "top", "glob": "builds/*.f", "command": "python3 gen_flist.py"}
  ]
})json";

}  // namespace

void run_slang(bool do_bench, BenchOutput& out) {
    const auto init_res = make_slang_initialize_result();
    const auto comp_list = make_slang_completion_list();
    const auto doc_syms = make_slang_document_symbols();

    const std::string init_json = rfl::json::write(init_res);
    const std::string comp_json = rfl::json::write(comp_list);
    const std::string syms_json = rfl::json::write(doc_syms);

    // Verify all LSP round-trips
    const auto init_parsed = rfl::json::read<lsp::InitializeResult>(init_json);
    const auto comp_parsed = rfl::json::read<lsp::CompletionList>(comp_json);
    const auto syms_parsed = rfl::json::read<std::vector<lsp::DocumentSymbol>>(syms_json);
    if (!init_parsed || !comp_parsed || !syms_parsed) {
        throw std::runtime_error("slang LSP JSON round-trip failed");
    }
    if (comp_parsed->items.size() != 128 || syms_parsed->size() != 8) {
        throw std::runtime_error("slang LSP JSON item count mismatch");
    }

    // Verify exact slang-server Config.cpp dual-parse (typed Config + rfl::Generic)
    const auto cfg_parsed = rfl::json::read<Config, rfl::DefaultIfMissing>(kSlangConfigJson);
    const auto cfg_generic = rfl::json::read<rfl::Generic>(kSlangConfigJson);
    if (!cfg_parsed || !cfg_generic) {
        throw std::runtime_error("slang Config JSON read failed");
    }

    const std::string cfg_schema = rfl::json::to_schema<Config>();
    if (cfg_schema.find("inlayHints") == std::string::npos) {
        throw std::runtime_error("slang Config schema missing inlayHints");
    }

    out.golden.emplace_back(
        "slang_lsp_json_fnv1a",
        fnv1a_64_hex(init_json + "\n" + comp_json + "\n" + syms_json + "\n" +
                     rfl::json::write(*cfg_parsed)));
    out.golden.emplace_back("schema_slang_config_fnv1a", fnv1a_64_hex(cfg_schema));

    if (!do_bench) {
        return;
    }

    const double lsp_read_us = measure_us([&]() -> std::size_t {
        const auto r1 = rfl::json::read<lsp::InitializeResult>(init_json);
        const auto r2 = rfl::json::read<lsp::CompletionList>(comp_json);
        const auto r3 = rfl::json::read<std::vector<lsp::DocumentSymbol>>(syms_json);
        if (!r1 || !r2 || !r3) {
            throw std::runtime_error("slang LSP read bench failed");
        }
        return r2->items.size() + r3->size();
    });

    const double lsp_write_us = measure_us([&]() -> std::size_t {
        const auto s1 = rfl::json::write(init_res);
        const auto s2 = rfl::json::write(comp_list);
        const auto s3 = rfl::json::write(doc_syms);
        return s1.size() + s2.size() + s3.size();
    });

    const double cfg_read_us = measure_us([&]() -> std::size_t {
        const auto c1 = rfl::json::read<Config, rfl::DefaultIfMissing>(kSlangConfigJson);
        const auto c2 = rfl::json::read<rfl::Generic>(kSlangConfigJson);
        if (!c1 || !c2) {
            throw std::runtime_error("slang Config read bench failed");
        }
        return c1->env.value().size() + c1->builds.value().size();
    });

    const double cfg_schema_us = measure_us([&]() -> std::size_t {
        const auto s = rfl::json::to_schema<Config>();
        return s.size();
    });

    out.metrics.emplace_back("slang_lsp_json_read_us", lsp_read_us);
    out.metrics.emplace_back("slang_lsp_json_write_us", lsp_write_us);
    out.metrics.emplace_back("slang_config_json_read_us", cfg_read_us);
    out.metrics.emplace_back("slang_config_schema_us", cfg_schema_us);
}

}  // namespace wb_consumer
