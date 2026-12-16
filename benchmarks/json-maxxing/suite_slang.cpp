#include "suite_internal.hpp"

#include "Config.h"
#include "JsonRpc.h"
#include "LspTypes.h"
#include "wcp/WcpTypes.h"

#include <rfl.hpp>
#include <rfl/Generic.hpp>
#include <rfl/json.hpp>

#include <array>
#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <type_traits>
#include <unordered_map>
#include <utility>
#include <vector>

// Lightweight out-of-line URI ctor matching slang-server/include/lsp/URI.h without uriparser.
URI::URI(const std::string& input) : underlying_(input), fsPath_(input) {}

namespace json_maxxing {
namespace {

lsp::InitializeResult make_slang_initialize_result() {
  return lsp::InitializeResult{
      .capabilities =
          lsp::ServerCapabilities{
              .positionEncoding =
                  std::optional<lsp::PositionEncodingKind>("utf-8"),
              .textDocumentSync =
                  lsp::TextDocumentSyncOptions{
                      .openClose = true,
                      .change = lsp::TextDocumentSyncKind::Incremental,
                      .save = lsp::SaveOptions{.includeText = true},
                  },
              .completionProvider =
                  lsp::CompletionOptions{
                      .triggerCharacters =
                          std::vector<std::string>{".", ":", "`", "$", "/"},
                      .resolveProvider = true,
                      .completionItem =
                          lsp::ServerCompletionItemOptions{
                              .labelDetailsSupport = true},
                  },
              .hoverProvider = true,
              .definitionProvider = true,
              .referencesProvider = true,
              .documentHighlightProvider = true,
              .documentSymbolProvider = true,
              .codeActionProvider = true,
              .codeLensProvider =
                  lsp::CodeLensOptions{.resolveProvider = false},
              .documentLinkProvider =
                  lsp::DocumentLinkOptions{.resolveProvider = false,
                                           .workDoneProgress = false},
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
              .inlayHintProvider =
                  lsp::InlayHintOptions{.resolveProvider = false},
          },
      .serverInfo =
          lsp::ServerInfo{.name = "slang-server", .version = "0.2.0"},
  };
}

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
          .value = "```systemverilog\nlogic [63:0] axi_channel_" +
                   std::to_string(i) + ";\n```\nAXI4-Stream bus signal.",
      };
    } else {
      item.documentation = "Signal port " + std::to_string(i);
    }
    item.sortText = std::to_string(1000 + i);
    list.items.push_back(std::move(item));
  }
  return list;
}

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
          .kind = (s % 3 == 0) ? lsp::SymbolKind::Property
                               : lsp::SymbolKind::Field,
          .range = rng,
          .selectionRange = rng,
      });
    }
    lsp::Range mod_rng{
        .start = lsp::Position{.line = static_cast<uint32_t>(m * 40),
                               .character = 0},
        .end = lsp::Position{.line = static_cast<uint32_t>((m + 1) * 40 - 1),
                             .character = 9},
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

const std::string kSlangConfigJson = R"json({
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

struct WcpBatch {
  wcp::Greeting greeting;
  wcp::AddVariables add_vars;
  wcp::AddScope add_scope;
  wcp::S2CMessage s2c_resp;
  wcp::S2CMessage s2c_evt_msg;
  wcp::S2CEvent ev_loaded;
  wcp::S2CEvent ev_goto;
  wcp::S2CEvent ev_drivers;
  wcp::S2CEvent ev_loads;
};

WcpBatch make_wcp_batch() {
  std::vector<wcp::VariablePath> vars;
  vars.reserve(16);
  for (int i = 0; i < 16; ++i) {
    vars.push_back("top.u_pcie_dma.u_axi_ch" + std::to_string(i) + ".tdata");
  }
  return WcpBatch{
      .greeting =
          wcp::Greeting{
              .type = "greeting",
              .version = "0",
              .commands = {"add_items", "get_item_list", "get_item_info",
                           "focus_item", "load", "waveforms_loaded",
                           "goto_declaration", "add_drivers", "add_loads"},
          },
      .add_vars =
          wcp::AddVariables{
              .type = "command",
              .command = "add_variables",
              .variables = std::move(vars),
          },
      .add_scope =
          wcp::AddScope{
              .type = "command",
              .command = "add_scope",
              .scope = "top.u_pcie_dma.u_tx_arbiter",
              .recursive = true,
          },
      .s2c_resp = wcp::S2CMessage{wcp::Response{.command = "add_variables"}},
      .s2c_evt_msg = wcp::S2CMessage{wcp::Event{.event = "waveforms_loaded"}},
      .ev_loaded =
          wcp::S2CEvent{wcp::WaveformsLoaded{
              .type = "event",
              .source = "/workspace/sim/runs/pcie_dma_top.fst",
          }},
      .ev_goto =
          wcp::S2CEvent{wcp::GotoDeclaration{
              .type = "event",
              .variable = "top.u_pcie_dma.csr_ctrl_reg",
          }},
      .ev_drivers =
          wcp::S2CEvent{wcp::AddDrivers{
              .type = "event",
              .variable = "top.u_pcie_dma.axi_rvalid",
          }},
      .ev_loads =
          wcp::S2CEvent{wcp::AddLoads{
              .type = "event",
              .variable = "top.u_pcie_dma.clk_core",
          }},
  };
}

struct SlangFixtures {
  lsp::InitializeResult init_obj;
  lsp::CompletionList comp_obj;
  std::vector<lsp::DocumentSymbol> syms_obj;
  std::string init_json, comp_json, syms_json;

  // Real 2-stage JSON-RPC pipeline fixtures (JsonRpc.h / JsonRpcServer.h)
  lsp::WorkspaceEdit rpc_edit_obj;
  std::string rpc_req_init_json;
  std::array<std::string, 4> rpc_req_did_change_json;
  std::string rpc_req_edit_json;
  std::string rpc_req_comp_json;
  std::string rpc_req_sym_json;
  std::string rpc_resp_init_json;
  std::string rpc_resp_comp_json;
  std::string rpc_resp_edit_json;

  std::optional<Config> cfg1_obj;
  std::optional<rfl::Generic> cfg2_obj;
  std::string cfg1_ser, cfg2_ser;

  std::optional<WcpBatch> wcp_obj;
  std::string wcp_greeting_json;
  std::string wcp_add_vars_json;
  std::string wcp_add_scope_json;
  std::string wcp_s2c_resp_json;
  std::string wcp_s2c_evt_json;
  std::string wcp_ev_loaded_json;
  std::string wcp_ev_goto_json;
  std::string wcp_ev_drivers_json;
  std::string wcp_ev_loads_json;
};

SlangFixtures g_slang;

lsp::InitializeParams make_slang_initialize_params() {
  lsp::WorkspaceClientCapabilities ws{};
  ws.applyEdit = true;
  ws.workspaceEdit = lsp::WorkspaceEditClientCapabilities{
      .documentChanges = true,
      .resourceOperations = std::vector<lsp::ResourceOperationKind>{"create", "rename", "delete"},
      .failureHandling = std::string("textOnlyTransactional"),
      .normalizesLineEndings = true,
      .metadataSupport = true,
      .snippetEditSupport = true,
  };
  ws.didChangeConfiguration =
      lsp::DidChangeConfigurationClientCapabilities{.dynamicRegistration = true};
  ws.didChangeWatchedFiles = lsp::DidChangeWatchedFilesClientCapabilities{
      .dynamicRegistration = true,
      .relativePatternSupport = true,
  };
  ws.symbol = lsp::WorkspaceSymbolClientCapabilities{
      .dynamicRegistration = true,
      .symbolKind =
          lsp::ClientSymbolKindOptions{
              .valueSet = std::vector<lsp::SymbolKind>{
                  lsp::SymbolKind::File, lsp::SymbolKind::Module, lsp::SymbolKind::Interface,
                  lsp::SymbolKind::Function, lsp::SymbolKind::Variable, lsp::SymbolKind::Constant,
                  lsp::SymbolKind::Struct, lsp::SymbolKind::Enum, lsp::SymbolKind::Property,
                  lsp::SymbolKind::Field},
          },
  };
  ws.executeCommand = lsp::ExecuteCommandClientCapabilities{.dynamicRegistration = true};
  ws.workspaceFolders = true;
  ws.configuration = true;
  ws.semanticTokens = lsp::SemanticTokensWorkspaceClientCapabilities{.refreshSupport = true};
  ws.codeLens = lsp::CodeLensWorkspaceClientCapabilities{.refreshSupport = true};
  ws.fileOperations = lsp::FileOperationClientCapabilities{
      .dynamicRegistration = true,
      .didCreate = true,
      .willCreate = true,
      .didRename = true,
      .willRename = true,
      .didDelete = true,
      .willDelete = true,
  };
  ws.inlayHint = lsp::InlayHintWorkspaceClientCapabilities{.refreshSupport = true};
  ws.diagnostics = lsp::DiagnosticWorkspaceClientCapabilities{.refreshSupport = true};

  lsp::TextDocumentClientCapabilities td{};
  td.synchronization = lsp::TextDocumentSyncClientCapabilities{
      .dynamicRegistration = true,
      .willSave = true,
      .willSaveWaitUntil = true,
      .didSave = true,
  };
  td.completion = lsp::CompletionClientCapabilities{
      .dynamicRegistration = true,
      .completionItem =
          lsp::ClientCompletionItemOptions{
              .snippetSupport = true,
              .commitCharactersSupport = true,
              .documentationFormat = std::vector<lsp::MarkupKind>{"markdown", "plaintext"},
              .deprecatedSupport = true,
              .preselectSupport = true,
              .insertReplaceSupport = true,
              .labelDetailsSupport = true,
          },
      .completionItemKind =
          lsp::ClientCompletionItemOptionsKind{
              .valueSet = std::vector<lsp::CompletionItemKind>{
                  lsp::CompletionItemKind::Text, lsp::CompletionItemKind::Method,
                  lsp::CompletionItemKind::Function, lsp::CompletionItemKind::Field,
                  lsp::CompletionItemKind::Variable, lsp::CompletionItemKind::Class,
                  lsp::CompletionItemKind::Interface, lsp::CompletionItemKind::Module,
                  lsp::CompletionItemKind::Property, lsp::CompletionItemKind::Enum,
                  lsp::CompletionItemKind::Keyword, lsp::CompletionItemKind::Snippet},
          },
      .insertTextMode = lsp::InsertTextMode::adjustIndentation,
      .contextSupport = true,
  };
  td.hover = lsp::HoverClientCapabilities{
      .dynamicRegistration = true,
      .contentFormat = std::vector<lsp::MarkupKind>{"markdown", "plaintext"},
  };
  td.signatureHelp = lsp::SignatureHelpClientCapabilities{
      .dynamicRegistration = true,
      .contextSupport = true,
  };
  td.declaration = lsp::DeclarationClientCapabilities{
      .dynamicRegistration = true,
      .linkSupport = true,
  };
  td.definition = lsp::DefinitionClientCapabilities{
      .dynamicRegistration = true,
      .linkSupport = true,
  };
  td.typeDefinition = lsp::TypeDefinitionClientCapabilities{
      .dynamicRegistration = true,
      .linkSupport = true,
  };
  td.implementation = lsp::ImplementationClientCapabilities{
      .dynamicRegistration = true,
      .linkSupport = true,
  };
  td.references = lsp::ReferenceClientCapabilities{.dynamicRegistration = true};
  td.documentHighlight = lsp::DocumentHighlightClientCapabilities{.dynamicRegistration = true};
  td.documentSymbol = lsp::DocumentSymbolClientCapabilities{
      .dynamicRegistration = true,
      .symbolKind =
          lsp::ClientSymbolKindOptions{
              .valueSet = std::vector<lsp::SymbolKind>{
                  lsp::SymbolKind::Module, lsp::SymbolKind::Interface, lsp::SymbolKind::Struct,
                  lsp::SymbolKind::Field, lsp::SymbolKind::Property, lsp::SymbolKind::Function},
          },
      .hierarchicalDocumentSymbolSupport = true,
      .labelSupport = true,
  };
  td.codeAction = lsp::CodeActionClientCapabilities{
      .dynamicRegistration = true,
      .isPreferredSupport = true,
      .disabledSupport = true,
      .dataSupport = true,
      .honorsChangeAnnotations = true,
  };
  td.codeLens = lsp::CodeLensClientCapabilities{.dynamicRegistration = true};
  td.documentLink = lsp::DocumentLinkClientCapabilities{
      .dynamicRegistration = true,
      .tooltipSupport = true,
  };
  td.formatting = lsp::DocumentFormattingClientCapabilities{.dynamicRegistration = true};
  td.rangeFormatting = lsp::DocumentRangeFormattingClientCapabilities{.dynamicRegistration = true};
  td.rename = lsp::RenameClientCapabilities{
      .dynamicRegistration = true,
      .prepareSupport = true,
      .honorsChangeAnnotations = true,
  };
  td.foldingRange = lsp::FoldingRangeClientCapabilities{
      .dynamicRegistration = true,
      .rangeLimit = 5000,
      .lineFoldingOnly = true,
  };
  td.publishDiagnostics = lsp::PublishDiagnosticsClientCapabilities{
      .versionSupport = true,
      .relatedInformation = true,
      .codeDescriptionSupport = true,
      .dataSupport = true,
  };
  td.callHierarchy = lsp::CallHierarchyClientCapabilities{.dynamicRegistration = true};
  td.inlayHint = lsp::InlayHintClientCapabilities{.dynamicRegistration = true};
  td.diagnostic = lsp::DiagnosticClientCapabilities{
      .dynamicRegistration = true,
      .relatedDocumentSupport = true,
      .relatedInformation = true,
      .codeDescriptionSupport = true,
      .dataSupport = true,
  };

  lsp::ClientCapabilities caps{};
  caps.workspace = std::move(ws);
  caps.textDocument = std::move(td);
  caps.window = lsp::WindowClientCapabilities{
      .workDoneProgress = true,
      .showDocument = lsp::ShowDocumentClientCapabilities{.support = true},
  };
  caps.general = lsp::GeneralClientCapabilities{
      .regularExpressions =
          lsp::RegularExpressionsClientCapabilities{.engine = "ECMAScript", .version = "ES2020"},
      .markdown = lsp::MarkdownClientCapabilities{.parser = "marked", .version = "1.1.0"},
      .positionEncodings = std::vector<lsp::PositionEncodingKind>{"utf-8", "utf-16"},
  };

  return lsp::InitializeParams{
      .processId = 48291,
      .clientInfo = lsp::ClientInfo{.name = "Visual Studio Code", .version = "1.96.2"},
      .locale = "en",
      .rootPath = "/workspace/rtl/pcie_dma",
      .rootUri = URI("file:///workspace/rtl/pcie_dma"),
      .capabilities = std::move(caps),
      .trace = std::string("off"),
      .workspaceFolders =
          std::vector<lsp::WorkspaceFolder>{
              lsp::WorkspaceFolder{.uri = URI("file:///workspace/rtl/pcie_dma"),
                                   .name = "pcie_dma"},
              lsp::WorkspaceFolder{.uri = URI("file:///workspace/ip/axi_fabric"),
                                   .name = "axi_fabric"},
          },
  };
}

std::array<lsp::DidChangeTextDocumentParams, 4> make_slang_did_change_batch() {
  std::array<lsp::DidChangeTextDocumentParams, 4> batch;
  // 3 incremental keystroke notifications (TextDocumentContentChangePartial)
  for (int k = 0; k < 3; ++k) {
    const uint32_t base_line = static_cast<uint32_t>(80 + k * 14);
    batch[static_cast<std::size_t>(k)] = lsp::DidChangeTextDocumentParams{
        .textDocument =
            lsp::VersionedTextDocumentIdentifier{
                .version = 10 + k,
                .uri = URI("file:///workspace/rtl/pcie_dma/pcie_dma_top.sv"),
            },
        .contentChanges =
            std::vector<lsp::TextDocumentContentChangeEvent>{
                lsp::TextDocumentContentChangePartial{
                    .range =
                        lsp::Range{
                            .start = lsp::Position{.line = base_line, .character = 12},
                            .end = lsp::Position{.line = base_line, .character = 24},
                        },
                    .rangeLength = 12u,
                    .text = "axi_ch" + std::to_string(k) + "_tvalid",
                },
                lsp::TextDocumentContentChangePartial{
                    .range =
                        lsp::Range{
                            .start = lsp::Position{.line = base_line + 1, .character = 4},
                            .end = lsp::Position{.line = base_line + 1, .character = 4},
                        },
                    .text = "assign axi_ch" + std::to_string(k) + "_tready = !fifo_full[" +
                            std::to_string(k) + "];\n",
                },
            },
    };
  }
  // 1 whole-document sync event (TextDocumentContentChangeWholeDocument)
  batch[3] = lsp::DidChangeTextDocumentParams{
      .textDocument =
          lsp::VersionedTextDocumentIdentifier{
              .version = 13,
              .uri = URI("file:///workspace/rtl/pcie_dma/axi_arbiter.sv"),
          },
      .contentChanges =
          std::vector<lsp::TextDocumentContentChangeEvent>{
              lsp::TextDocumentContentChangeWholeDocument{
                  .text = "module axi_arbiter #(parameter int N = 8) (\n"
                          "  input  logic         clk,\n"
                          "  input  logic         rst_n,\n"
                          "  input  logic [N-1:0] req_i,\n"
                          "  output logic [N-1:0] gnt_o\n"
                          ");\n"
                          "  logic [N-1:0] mask_q;\n"
                          "  assign gnt_o = req_i & ~(req_i - 1'b1);\n"
                          "endmodule\n",
              },
          },
  };
  return batch;
}

lsp::WorkspaceEdit make_slang_workspace_edit() {
  using DocChange =
      rfl::Variant<lsp::TextDocumentEdit, lsp::CreateFile, lsp::RenameFile, lsp::DeleteFile>;
  using EditVariant = rfl::Variant<lsp::TextEdit, lsp::AnnotatedTextEdit, lsp::SnippetTextEdit>;

  std::vector<DocChange> doc_changes;
  doc_changes.reserve(10);

  // 4 TextDocumentEdit entries exercising TextEdit (alt 0) & SnippetTextEdit (alt 2)
  for (int f = 0; f < 4; ++f) {
    std::vector<EditVariant> edits;
    edits.reserve(8);
    for (int e = 0; e < 6; ++e) {
      const uint32_t line = static_cast<uint32_t>(20 + f * 30 + e * 5);
      edits.push_back(lsp::TextEdit{
          .range =
              lsp::Range{
                  .start = lsp::Position{.line = line, .character = 8},
                  .end = lsp::Position{.line = line, .character = 22},
              },
          .newText = "dma_ring_" + std::to_string(f) + "_desc_" + std::to_string(e),
      });
    }
    for (int s = 0; s < 2; ++s) {
      const uint32_t line = static_cast<uint32_t>(60 + f * 30 + s * 4);
      edits.push_back(lsp::SnippetTextEdit{
          .range =
              lsp::Range{
                  .start = lsp::Position{.line = line, .character = 2},
                  .end = lsp::Position{.line = line, .character = 2},
              },
          .snippet =
              lsp::StringValue{
                  .kind = {},
                  .value = "logic [${1:63}:0] dma_ch" + std::to_string(f) + "_lane" +
                           std::to_string(s) + ";",
              },
      });
    }
    doc_changes.push_back(lsp::TextDocumentEdit{
        .textDocument =
            lsp::OptionalVersionedTextDocumentIdentifier{
                .version = 10 + f,
                .uri = URI("file:///workspace/rtl/pcie_dma/dma_eng_" + std::to_string(f) + ".sv"),
            },
        .edits = std::move(edits),
    });
  }

  // 2 CreateFile entries (alt 1)
  for (int i = 0; i < 2; ++i) {
    doc_changes.push_back(lsp::CreateFile{
        .kind = {},
        .uri = URI("file:///workspace/rtl/pcie_dma/dma_ring_pkg_" + std::to_string(i) + ".sv"),
        .options = lsp::CreateFileOptions{.overwrite = true, .ignoreIfExists = false},
        .annotationId = std::string("refactor.dma_split"),
    });
  }

  // 2 RenameFile entries (alt 2)
  for (int i = 0; i < 2; ++i) {
    doc_changes.push_back(lsp::RenameFile{
        .kind = {},
        .oldUri = URI("file:///workspace/rtl/pcie_dma/legacy_ch" + std::to_string(i) + ".sv"),
        .newUri = URI("file:///workspace/rtl/pcie_dma/axi_ch" + std::to_string(i) + ".sv"),
        .options = lsp::RenameFileOptions{.overwrite = false, .ignoreIfExists = true},
        .annotationId = std::string("refactor.dma_split"),
    });
  }

  // 2 DeleteFile entries (alt 3)
  for (int i = 0; i < 2; ++i) {
    doc_changes.push_back(lsp::DeleteFile{
        .kind = {},
        .uri = URI("file:///workspace/rtl/pcie_dma/deprecated_fifo_" + std::to_string(i) + ".sv"),
        .options = lsp::DeleteFileOptions{.recursive = false, .ignoreIfNotExists = true},
        .annotationId = std::string("refactor.dma_split"),
    });
  }

  // Single-entry map guarantees deterministic wire order for golden FNV-1a parity.
  std::unordered_map<std::string, lsp::ChangeAnnotation> annotations;
  annotations.emplace(
      "refactor.dma_split",
      lsp::ChangeAnnotation{
          .label = "Split DMA ring channels into per-lane SystemVerilog packages",
          .needsConfirmation = false,
          .description = "Automated slang-server workspace refactoring",
      });

  return lsp::WorkspaceEdit{
      .changes = std::nullopt,
      .documentChanges = std::move(doc_changes),
      .changeAnnotations = std::move(annotations),
  };
}

lsp::CompletionParams make_slang_completion_params() {
  return lsp::CompletionParams{
      .context =
          lsp::CompletionContext{
              .triggerKind = lsp::CompletionTriggerKind::TriggerCharacter,
              .triggerCharacter = std::string("."),
          },
      .textDocument =
          lsp::TextDocumentIdentifier{
              .uri = URI("file:///workspace/rtl/pcie_dma/pcie_dma_top.sv"),
          },
      .position = lsp::Position{.line = 142, .character = 28},
      .workDoneToken = lsp::ProgressToken(7),
      .partialResultToken = lsp::ProgressToken(std::string("comp-tok-42")),
  };
}

lsp::DocumentSymbolParams make_slang_document_symbol_params() {
  return lsp::DocumentSymbolParams{
      .textDocument =
          lsp::TextDocumentIdentifier{
              .uri = URI("file:///workspace/rtl/pcie_dma/pcie_dma_top.sv"),
          },
      .workDoneToken = lsp::ProgressToken(8),
      .partialResultToken = lsp::ProgressToken(std::string("sym-tok-99")),
  };
}

template <class ExpectedAlt, class UnionT>
void verify_tagged_alt(const UnionT& u, const char* label) {
  bool ok = false;
  rfl::visit(
      [&](const auto& alt) {
        if constexpr (std::is_same_v<std::decay_t<decltype(alt)>, ExpectedAlt>) {
          ok = true;
        }
      },
      u);
  if (!ok) {
    throw std::runtime_error(std::string("slang WCP TaggedUnion mismatch: ") + label);
  }
}

}  // namespace

void init_slang(const SuitePaths&) {
  // 1. LSP
  g_slang.init_obj = make_slang_initialize_result();
  g_slang.comp_obj = make_slang_completion_list();
  g_slang.syms_obj = make_slang_document_symbols();
  g_slang.init_json = rfl::json::write(g_slang.init_obj);
  g_slang.comp_json = rfl::json::write(g_slang.comp_obj);
  g_slang.syms_json = rfl::json::write(g_slang.syms_obj);

  auto s1 = rfl::json::read<lsp::InitializeResult>(g_slang.init_json);
  auto s2 = rfl::json::read<lsp::CompletionList>(g_slang.comp_json);
  auto s3 = rfl::json::read<std::vector<lsp::DocumentSymbol>>(g_slang.syms_json);
  if (!s1 || !s2 || !s3 || s2->items.size() != 128 || s3->size() != 8) {
    throw std::runtime_error("slang LSP JSON round-trip failed");
  }
  const std::string lsp_hash = fnv1a_64_hex(
      g_slang.init_json + "\n" + g_slang.comp_json + "\n" + g_slang.syms_json);
  const double lsp_bytes = static_cast<double>(
      g_slang.init_json.size() + g_slang.comp_json.size() + g_slang.syms_json.size());

  // 2. Config (Config with DefaultIfMissing + rfl::Generic)
  auto c1 = rfl::json::read<Config, rfl::DefaultIfMissing>(kSlangConfigJson);
  auto c2 = rfl::json::read<rfl::Generic>(kSlangConfigJson);
  if (!c1 || !c2) {
    throw std::runtime_error("slang Config JSON read failed");
  }
  g_slang.cfg1_obj = std::move(*c1);
  g_slang.cfg2_obj = std::move(*c2);
  g_slang.cfg1_ser = rfl::json::write(*g_slang.cfg1_obj);
  g_slang.cfg2_ser = rfl::json::write(*g_slang.cfg2_obj);
  auto c1_re = rfl::json::read<Config, rfl::DefaultIfMissing>(g_slang.cfg1_ser);
  auto c2_re = rfl::json::read<rfl::Generic>(g_slang.cfg2_ser);
  if (!c1_re || !c2_re || c1_re->env.value().size() != 3 || c1_re->builds.value().size() != 1) {
    throw std::runtime_error("slang Config JSON round-trip failed");
  }
  const std::string cfg_hash = fnv1a_64_hex(g_slang.cfg1_ser + "\n" + g_slang.cfg2_ser);

  // 3. WCP (Greeting, AddVariables, AddScope, S2CMessage both alts, S2CEvent all 4 alts)
  g_slang.wcp_obj = make_wcp_batch();
  const auto& w = *g_slang.wcp_obj;
  g_slang.wcp_greeting_json = rfl::json::write(w.greeting);
  g_slang.wcp_add_vars_json = rfl::json::write(w.add_vars);
  g_slang.wcp_add_scope_json = rfl::json::write(w.add_scope);
  g_slang.wcp_s2c_resp_json = rfl::json::write(w.s2c_resp);
  g_slang.wcp_s2c_evt_json = rfl::json::write(w.s2c_evt_msg);
  g_slang.wcp_ev_loaded_json = rfl::json::write(w.ev_loaded);
  g_slang.wcp_ev_goto_json = rfl::json::write(w.ev_goto);
  g_slang.wcp_ev_drivers_json = rfl::json::write(w.ev_drivers);
  g_slang.wcp_ev_loads_json = rfl::json::write(w.ev_loads);

  auto wg = rfl::json::read<wcp::Greeting>(g_slang.wcp_greeting_json);
  auto wav = rfl::json::read<wcp::AddVariables>(g_slang.wcp_add_vars_json);
  auto was = rfl::json::read<wcp::AddScope>(g_slang.wcp_add_scope_json);
  auto wsr = rfl::json::read<wcp::S2CMessage>(g_slang.wcp_s2c_resp_json);
  auto wse = rfl::json::read<wcp::S2CMessage>(g_slang.wcp_s2c_evt_json);
  auto we1 = rfl::json::read<wcp::S2CEvent>(g_slang.wcp_ev_loaded_json);
  auto we2 = rfl::json::read<wcp::S2CEvent>(g_slang.wcp_ev_goto_json);
  auto we3 = rfl::json::read<wcp::S2CEvent>(g_slang.wcp_ev_drivers_json);
  auto we4 = rfl::json::read<wcp::S2CEvent>(g_slang.wcp_ev_loads_json);
  if (!wg || !wav || !was || !wsr || !wse || !we1 || !we2 || !we3 || !we4) {
    throw std::runtime_error("slang WCP JSON read failed");
  }
  if (wg->commands.size() != 9 || wav->variables.size() != 16 || !was->recursive) {
    throw std::runtime_error("slang WCP field mismatch");
  }
  verify_tagged_alt<wcp::Response>(*wsr, "S2CMessage::Response");
  verify_tagged_alt<wcp::Event>(*wse, "S2CMessage::Event");
  verify_tagged_alt<wcp::WaveformsLoaded>(*we1, "S2CEvent::WaveformsLoaded");
  verify_tagged_alt<wcp::GotoDeclaration>(*we2, "S2CEvent::GotoDeclaration");
  verify_tagged_alt<wcp::AddDrivers>(*we3, "S2CEvent::AddDrivers");
  verify_tagged_alt<wcp::AddLoads>(*we4, "S2CEvent::AddLoads");

  const std::string wcp_all =
      g_slang.wcp_greeting_json + "\n" + g_slang.wcp_add_vars_json + "\n" +
      g_slang.wcp_add_scope_json + "\n" + g_slang.wcp_s2c_resp_json + "\n" +
      g_slang.wcp_s2c_evt_json + "\n" + g_slang.wcp_ev_loaded_json + "\n" +
      g_slang.wcp_ev_goto_json + "\n" + g_slang.wcp_ev_drivers_json + "\n" +
      g_slang.wcp_ev_loads_json;
  const std::string wcp_hash = fnv1a_64_hex(wcp_all);
  const double wcp_bytes = static_cast<double>(
      g_slang.wcp_greeting_json.size() + g_slang.wcp_add_vars_json.size() +
      g_slang.wcp_add_scope_json.size() + g_slang.wcp_s2c_resp_json.size() +
      g_slang.wcp_s2c_evt_json.size() + g_slang.wcp_ev_loaded_json.size() +
      g_slang.wcp_ev_goto_json.size() + g_slang.wcp_ev_drivers_json.size() +
      g_slang.wcp_ev_loads_json.size());

  // Register 6 workloads
  add_case("slang_lsp_read", "consumer", "slang", "read", lsp_bytes, lsp_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r1 = rfl::json::read<lsp::InitializeResult>(g_slang.init_json);
               auto r2 = rfl::json::read<lsp::CompletionList>(g_slang.comp_json);
               auto r3 = rfl::json::read<std::vector<lsp::DocumentSymbol>>(g_slang.syms_json);
               sink += r2->items.size() + r3->size();
             }
             return sink;
           });
  add_case("slang_lsp_write", "consumer", "slang", "write", lsp_bytes, lsp_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto s1 = rfl::json::write(g_slang.init_obj);
               auto s2 = rfl::json::write(g_slang.comp_obj);
               auto s3 = rfl::json::write(g_slang.syms_obj);
               sink += s1.size() + s2.size() + s3.size();
             }
             return sink;
           });

  add_case("slang_config_read", "consumer", "slang", "read",
           2.0 * static_cast<double>(kSlangConfigJson.size()), cfg_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r1 = rfl::json::read<Config, rfl::DefaultIfMissing>(kSlangConfigJson);
               auto r2 = rfl::json::read<rfl::Generic>(kSlangConfigJson);
               sink += r1->env.value().size() + r1->builds.value().size() +
                       static_cast<uint64_t>(r2.has_value());
             }
             return sink;
           });
  add_case("slang_config_write", "consumer", "slang", "write",
           static_cast<double>(g_slang.cfg1_ser.size() + g_slang.cfg2_ser.size()), cfg_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto s1 = rfl::json::write(*g_slang.cfg1_obj);
               auto s2 = rfl::json::write(*g_slang.cfg2_obj);
               sink += s1.size() + s2.size();
             }
             return sink;
           });

  add_case("slang_wcp_read", "consumer", "slang", "read", wcp_bytes, wcp_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r1 = rfl::json::read<wcp::Greeting>(g_slang.wcp_greeting_json);
               auto r2 = rfl::json::read<wcp::AddVariables>(g_slang.wcp_add_vars_json);
               auto r3 = rfl::json::read<wcp::AddScope>(g_slang.wcp_add_scope_json);
               auto r4 = rfl::json::read<wcp::S2CMessage>(g_slang.wcp_s2c_resp_json);
               auto r5 = rfl::json::read<wcp::S2CMessage>(g_slang.wcp_s2c_evt_json);
               auto r6 = rfl::json::read<wcp::S2CEvent>(g_slang.wcp_ev_loaded_json);
               auto r7 = rfl::json::read<wcp::S2CEvent>(g_slang.wcp_ev_goto_json);
               auto r8 = rfl::json::read<wcp::S2CEvent>(g_slang.wcp_ev_drivers_json);
               auto r9 = rfl::json::read<wcp::S2CEvent>(g_slang.wcp_ev_loads_json);
               sink += r1->commands.size() + r2->variables.size() +
                       static_cast<uint64_t>(r3->recursive) +
                       static_cast<uint64_t>(r4.has_value() + r5.has_value() +
                                             r6.has_value() + r7.has_value() +
                                             r8.has_value() + r9.has_value());
             }
             return sink;
           });
  add_case("slang_wcp_write", "consumer", "slang", "write", wcp_bytes, wcp_hash,
           [](int iters) -> uint64_t {
             const auto& b = *g_slang.wcp_obj;
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               sink += rfl::json::write(b.greeting).size() +
                       rfl::json::write(b.add_vars).size() +
                       rfl::json::write(b.add_scope).size() +
                       rfl::json::write(b.s2c_resp).size() +
                       rfl::json::write(b.s2c_evt_msg).size() +
                       rfl::json::write(b.ev_loaded).size() +
                       rfl::json::write(b.ev_goto).size() +
                       rfl::json::write(b.ev_drivers).size() +
                       rfl::json::write(b.ev_loads).size();
             }
             return sink;
           });

  // 4. Real 2-stage JSON-RPC pipeline (JsonRpc.h + JsonRpcServer.h):
  //    Inbound:  rfl::json::read<lsp::RpcRequest> -> rfl::from_generic<P, rfl::UnderlyingEnums>
  //    Outbound: rfl::to_generic<rfl::UnderlyingEnums> -> rfl::json::write<rfl::UnderlyingEnums>(RpcResponse)
  auto rpc_init_params = make_slang_initialize_params();
  auto rpc_did_changes = make_slang_did_change_batch();
  g_slang.rpc_edit_obj = make_slang_workspace_edit();
  auto rpc_comp_params = make_slang_completion_params();
  auto rpc_sym_params = make_slang_document_symbol_params();

  auto encode_req = [](std::optional<lsp::ID_t> id, const char* method, const auto& params) {
    return rfl::json::write<rfl::UnderlyingEnums>(lsp::RpcRequest{
        .jsonrpc = "2.0",
        .id = std::move(id),
        .method = method,
        .params = rfl::to_generic<rfl::UnderlyingEnums>(params),
    });
  };
  g_slang.rpc_req_init_json = encode_req(lsp::ID_t{1}, "initialize", rpc_init_params);
  for (std::size_t i = 0; i < 4; ++i) {
    g_slang.rpc_req_did_change_json[i] =
        encode_req(std::nullopt, "textDocument/didChange", rpc_did_changes[i]);
  }
  g_slang.rpc_req_edit_json =
      encode_req(lsp::ID_t{2}, "workspace/applyEdit", g_slang.rpc_edit_obj);
  g_slang.rpc_req_comp_json =
      encode_req(lsp::ID_t{3}, "textDocument/completion", rpc_comp_params);
  g_slang.rpc_req_sym_json =
      encode_req(lsp::ID_t{4}, "textDocument/documentSymbol", rpc_sym_params);

  // Verify full 2-stage inbound decode + canonical re-encode for golden hash parity.
  auto decode_req = []<class P>(const std::string& wire, const char* label) -> P {
    auto req = rfl::json::read<lsp::RpcRequest>(wire);
    if (!req || !req->params) {
      throw std::runtime_error(std::string("slang RPC RpcRequest read failed: ") + label);
    }
    auto parsed = rfl::from_generic<P, rfl::UnderlyingEnums>(*req->params);
    if (!parsed) {
      throw std::runtime_error(std::string("slang RPC from_generic failed (") + label +
                               "): " + parsed.error().what());
    }
    return std::move(*parsed);
  };

  auto dec_init = decode_req.operator()<lsp::InitializeParams>(g_slang.rpc_req_init_json, "init");
  if (!dec_init.workspaceFolders || dec_init.workspaceFolders->size() != 2 ||
      !dec_init.capabilities.textDocument || !dec_init.capabilities.workspace) {
    throw std::runtime_error("slang RPC InitializeParams field mismatch");
  }
  std::string rpc_read_canon =
      rfl::json::write<rfl::UnderlyingEnums>(rfl::to_generic<rfl::UnderlyingEnums>(dec_init));

  for (std::size_t i = 0; i < 4; ++i) {
    auto dec_dc = decode_req.operator()<lsp::DidChangeTextDocumentParams>(
        g_slang.rpc_req_did_change_json[i], "didChange");
    if (dec_dc.contentChanges.empty()) {
      throw std::runtime_error("slang RPC DidChangeTextDocumentParams empty");
    }
    rpc_read_canon.push_back('\n');
    rpc_read_canon.append(
        rfl::json::write<rfl::UnderlyingEnums>(rfl::to_generic<rfl::UnderlyingEnums>(dec_dc)));
  }

  auto dec_edit = decode_req.operator()<lsp::WorkspaceEdit>(g_slang.rpc_req_edit_json, "edit");
  if (!dec_edit.documentChanges || dec_edit.documentChanges->size() != 10) {
    throw std::runtime_error("slang RPC WorkspaceEdit documentChanges mismatch");
  }
  rpc_read_canon.push_back('\n');
  rpc_read_canon.append(
      rfl::json::write<rfl::UnderlyingEnums>(rfl::to_generic<rfl::UnderlyingEnums>(dec_edit)));

  auto dec_comp =
      decode_req.operator()<lsp::CompletionParams>(g_slang.rpc_req_comp_json, "completion");
  auto dec_sym =
      decode_req.operator()<lsp::DocumentSymbolParams>(g_slang.rpc_req_sym_json, "docSymbol");
  if (!dec_comp.context ||
      dec_comp.context->triggerKind != lsp::CompletionTriggerKind::TriggerCharacter ||
      dec_sym.textDocument.uri.str().empty()) {
    throw std::runtime_error("slang RPC Completion/DocumentSymbol mismatch");
  }
  rpc_read_canon.push_back('\n');
  rpc_read_canon.append(
      rfl::json::write<rfl::UnderlyingEnums>(rfl::to_generic<rfl::UnderlyingEnums>(dec_comp)));
  rpc_read_canon.push_back('\n');
  rpc_read_canon.append(
      rfl::json::write<rfl::UnderlyingEnums>(rfl::to_generic<rfl::UnderlyingEnums>(dec_sym)));

  const std::string rpc_read_hash = fnv1a_64_hex(rpc_read_canon);
  double rpc_read_bytes = static_cast<double>(g_slang.rpc_req_init_json.size() +
                                              g_slang.rpc_req_edit_json.size() +
                                              g_slang.rpc_req_comp_json.size() +
                                              g_slang.rpc_req_sym_json.size());
  for (const auto& s : g_slang.rpc_req_did_change_json) {
    rpc_read_bytes += static_cast<double>(s.size());
  }

  // Outbound 2-stage pipeline: to_generic<UnderlyingEnums> -> write<UnderlyingEnums>(RpcResponse)
  auto encode_resp = [](int id, const auto& result) {
    return rfl::json::write<rfl::UnderlyingEnums>(lsp::RpcResponse{
        .jsonrpc = "2.0",
        .id = lsp::ID_t{id},
        .result = rfl::to_generic<rfl::UnderlyingEnums>(result),
    });
  };
  g_slang.rpc_resp_init_json = encode_resp(1, g_slang.init_obj);
  g_slang.rpc_resp_comp_json = encode_resp(3, g_slang.comp_obj);
  g_slang.rpc_resp_edit_json = encode_resp(2, g_slang.rpc_edit_obj);

  // Sanity-check outbound responses parse back as RpcResponse + typed payload
  auto r_init_chk = rfl::json::read<lsp::RpcResponse>(g_slang.rpc_resp_init_json);
  auto r_comp_chk = rfl::json::read<lsp::RpcResponse>(g_slang.rpc_resp_comp_json);
  auto r_edit_chk = rfl::json::read<lsp::RpcResponse>(g_slang.rpc_resp_edit_json);
  if (!r_init_chk || !r_init_chk->result || !r_comp_chk || !r_comp_chk->result ||
      !r_edit_chk || !r_edit_chk->result) {
    throw std::runtime_error("slang RPC outbound RpcResponse parse failed");
  }
  auto r_comp_typed =
      rfl::from_generic<lsp::CompletionList, rfl::UnderlyingEnums>(*r_comp_chk->result);
  if (!r_comp_typed || r_comp_typed->items.size() != 128) {
    throw std::runtime_error("slang RPC outbound CompletionList round-trip failed");
  }

  const std::string rpc_write_hash = fnv1a_64_hex(
      g_slang.rpc_resp_init_json + "\n" + g_slang.rpc_resp_comp_json + "\n" +
      g_slang.rpc_resp_edit_json);
  const double rpc_write_bytes = static_cast<double>(
      g_slang.rpc_resp_init_json.size() + g_slang.rpc_resp_comp_json.size() +
      g_slang.rpc_resp_edit_json.size());

  add_case("slang_lsp_rpc_read", "consumer", "slang", "read", rpc_read_bytes, rpc_read_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto q1 = rfl::json::read<lsp::RpcRequest>(g_slang.rpc_req_init_json);
               auto p1 = rfl::from_generic<lsp::InitializeParams, rfl::UnderlyingEnums>(*q1->params);
               sink += p1->workspaceFolders->size();

               // Production slang-server runs from_generic<DidChangeTextDocumentParams> twice per
               // keystroke: once in getDidChangeKey() (cancellation) and once in notification dispatch.
               for (const auto& dc_wire : g_slang.rpc_req_did_change_json) {
                 auto qdc = rfl::json::read<lsp::RpcRequest>(dc_wire);
                 auto dc_key =
                     rfl::from_generic<lsp::DidChangeTextDocumentParams, rfl::UnderlyingEnums>(
                         *qdc->params);
                 auto dc_val =
                     rfl::from_generic<lsp::DidChangeTextDocumentParams, rfl::UnderlyingEnums>(
                         *qdc->params);
                 sink += dc_key->textDocument.uri.str().size() + dc_val->contentChanges.size();
               }

               auto q2 = rfl::json::read<lsp::RpcRequest>(g_slang.rpc_req_edit_json);
               auto p2 = rfl::from_generic<lsp::WorkspaceEdit, rfl::UnderlyingEnums>(*q2->params);
               sink += p2->documentChanges->size();

               auto q3 = rfl::json::read<lsp::RpcRequest>(g_slang.rpc_req_comp_json);
               auto p3 =
                   rfl::from_generic<lsp::CompletionParams, rfl::UnderlyingEnums>(*q3->params);
               sink += p3->position.line;

               auto q4 = rfl::json::read<lsp::RpcRequest>(g_slang.rpc_req_sym_json);
               auto p4 =
                   rfl::from_generic<lsp::DocumentSymbolParams, rfl::UnderlyingEnums>(*q4->params);
               sink += p4->textDocument.uri.str().size();
             }
             return sink;
           });

  add_case("slang_lsp_rpc_write", "consumer", "slang", "write", rpc_write_bytes, rpc_write_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto s1 = rfl::json::write<rfl::UnderlyingEnums>(lsp::RpcResponse{
                   .jsonrpc = "2.0",
                   .id = lsp::ID_t{1},
                   .result = rfl::to_generic<rfl::UnderlyingEnums>(g_slang.init_obj),
               });
               auto s2 = rfl::json::write<rfl::UnderlyingEnums>(lsp::RpcResponse{
                   .jsonrpc = "2.0",
                   .id = lsp::ID_t{3},
                   .result = rfl::to_generic<rfl::UnderlyingEnums>(g_slang.comp_obj),
               });
               auto s3 = rfl::json::write<rfl::UnderlyingEnums>(lsp::RpcResponse{
                   .jsonrpc = "2.0",
                   .id = lsp::ID_t{2},
                   .result = rfl::to_generic<rfl::UnderlyingEnums>(g_slang.rpc_edit_obj),
               });
               sink += s1.size() + s2.size() + s3.size();
             }
             return sink;
           });
}

}  // namespace json_maxxing
