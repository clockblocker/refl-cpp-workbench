#include "suite_internal.hpp"

#include <rfl.hpp>
#include <rfl/Literal.hpp>
#include <rfl/TaggedUnion.hpp>
#include <rfl/Variant.hpp>
#include <rfl/json.hpp>

#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

// Faithful V0_main-compatible adaptation of clockblocker/solidity#3
// (libyul/AsmJsonSchema.h): preserves all 16 Yul AST DTO structs, the
// 11-alternative recursive TaggedUnion<"nodeType", ...> YulStatement,
// the 3-alternative recursive TaggedUnion<"nodeType", ...> YulExpression,
// Nullable<T> Reflector, and all 18 rfl::Literal fields. Only rfl::DefaultVal
// (showcase-only) is dropped from YulAssignment::value / YulVariableDeclaration::value.
namespace solidity::yul::ast_json {

template <typename T>
struct Nullable {
  std::optional<T> value;
};

struct YulExpression;
struct YulStatement;

struct YulIdentifier {
  rfl::Literal<"YulIdentifier"> nodeType{};
  std::string src;
  std::optional<std::string> nativeSrc;
  std::string name;
};

struct YulTypedName {
  rfl::Literal<"YulTypedName"> nodeType{};
  std::string src;
  std::optional<std::string> nativeSrc;
  std::string name;
  std::optional<std::string> type;
};

struct YulLiteral {
  rfl::Literal<"YulLiteral"> nodeType{};
  std::string src;
  std::optional<std::string> nativeSrc;
  rfl::Literal<"number", "bool", "string"> kind{};
  std::optional<std::string> type;
  std::optional<std::string> value;
  std::optional<std::string> hexValue;
};

struct YulFunctionCall {
  rfl::Literal<"YulFunctionCall"> nodeType{};
  std::string src;
  std::optional<std::string> nativeSrc;
  YulIdentifier functionName;
  std::vector<YulExpression> arguments;
};

struct YulExpression {
  using ReflectionType = rfl::TaggedUnion<"nodeType", YulIdentifier, YulLiteral, YulFunctionCall>;

  ReflectionType value;

  ReflectionType const& reflection() const { return value; }
};

struct YulBlock {
  rfl::Literal<"YulBlock"> nodeType{};
  std::string src;
  std::optional<std::string> nativeSrc;
  std::vector<YulStatement> statements;
};

struct YulBreak {
  rfl::Literal<"YulBreak"> nodeType{};
  std::string src;
  std::optional<std::string> nativeSrc;
};

struct YulContinue {
  rfl::Literal<"YulContinue"> nodeType{};
  std::string src;
  std::optional<std::string> nativeSrc;
};

struct YulLeave {
  rfl::Literal<"YulLeave"> nodeType{};
  std::string src;
  std::optional<std::string> nativeSrc;
};

struct YulExpressionStatement {
  rfl::Literal<"YulExpressionStatement"> nodeType{};
  std::string src;
  std::optional<std::string> nativeSrc;
  YulExpression expression;
};

struct YulAssignment {
  rfl::Literal<"YulAssignment"> nodeType{};
  std::string src;
  std::optional<std::string> nativeSrc;
  std::optional<std::vector<YulIdentifier>> variableNames;
  Nullable<YulExpression> value{};
};

struct YulVariableDeclaration {
  rfl::Literal<"YulVariableDeclaration"> nodeType{};
  std::string src;
  std::optional<std::string> nativeSrc;
  std::optional<std::vector<YulTypedName>> variables;
  Nullable<YulExpression> value{};
};

struct YulFunctionDefinition {
  rfl::Literal<"YulFunctionDefinition"> nodeType{};
  std::string src;
  std::optional<std::string> nativeSrc;
  std::string name;
  std::optional<std::vector<YulTypedName>> parameters;
  std::optional<std::vector<YulTypedName>> returnVariables;
  YulBlock body;
};

struct YulIf {
  rfl::Literal<"YulIf"> nodeType{};
  std::string src;
  std::optional<std::string> nativeSrc;
  YulExpression condition;
  YulBlock body;
};

struct YulCase {
  rfl::Literal<"YulCase"> nodeType{};
  std::string src;
  std::optional<std::string> nativeSrc;
  rfl::Variant<YulLiteral, rfl::Literal<"default">> value;
  YulBlock body;
};

struct YulSwitch {
  rfl::Literal<"YulSwitch"> nodeType{};
  std::string src;
  std::optional<std::string> nativeSrc;
  YulExpression expression;
  std::optional<std::vector<YulCase>> cases;
};

struct YulForLoop {
  rfl::Literal<"YulForLoop"> nodeType{};
  std::string src;
  std::optional<std::string> nativeSrc;
  YulBlock pre;
  YulExpression condition;
  YulBlock post;
  YulBlock body;
};

struct YulStatement {
  using ReflectionType = rfl::TaggedUnion<
      "nodeType", YulBreak, YulContinue, YulLeave, YulExpressionStatement, YulAssignment,
      YulVariableDeclaration, YulFunctionDefinition, YulIf, YulSwitch, YulForLoop, YulBlock>;

  ReflectionType value;

  ReflectionType const& reflection() const { return value; }
};

}  // namespace solidity::yul::ast_json

namespace rfl {

template <typename T>
struct Reflector<solidity::yul::ast_json::Nullable<T>> {
  using ReflType = std::optional<T>;

  static solidity::yul::ast_json::Nullable<T> to(ReflType _value) noexcept {
    return solidity::yul::ast_json::Nullable<T>{std::move(_value)};
  }

  static ReflType const& from(solidity::yul::ast_json::Nullable<T> const& _nullable) noexcept {
    return _nullable.value;
  }
};

}  // namespace rfl

namespace json_guinea_pigs {
namespace {

using namespace solidity::yul::ast_json;

YulIdentifier make_id(std::string name, std::string src) {
  return YulIdentifier{.src = std::move(src), .nativeSrc = std::nullopt, .name = std::move(name)};
}

YulTypedName make_typed(std::string name, std::string src) {
  return YulTypedName{
      .src = std::move(src), .nativeSrc = std::nullopt, .name = std::move(name), .type = ""};
}

YulExpression make_id_expr(std::string name, std::string src) {
  return YulExpression{make_id(std::move(name), std::move(src))};
}

YulExpression make_num_lit(std::string val, std::string src) {
  return YulExpression{YulLiteral{
      .src = std::move(src),
      .nativeSrc = std::nullopt,
      .kind = rfl::Literal<"number", "bool", "string">::make<"number">(),
      .type = "",
      .value = std::move(val),
      .hexValue = std::nullopt,
  }};
}

YulExpression make_str_lit(std::string val, std::string hex, std::string src) {
  return YulExpression{YulLiteral{
      .src = std::move(src),
      .nativeSrc = std::nullopt,
      .kind = rfl::Literal<"number", "bool", "string">::make<"string">(),
      .type = "",
      .value = std::move(val),
      .hexValue = std::move(hex),
  }};
}

YulExpression make_call(std::string fn, std::vector<YulExpression> args, std::string src) {
  return YulExpression{YulFunctionCall{
      .src = src,
      .nativeSrc = std::nullopt,
      .functionName = make_id(std::move(fn), src),
      .arguments = std::move(args),
  }};
}

YulBlock make_yul_contract_ast() {
  YulBlock root{.src = "0:48000:0", .nativeSrc = "0:48000:0", .statements = {}};

  // Build 12 realistic EVM Yul helper/dispatcher functions exercising every
  // single one of the 11 YulStatement TaggedUnion alternatives + deep nested calls.
  for (int fn_idx = 0; fn_idx < 12; ++fn_idx) {
    const std::string tag = std::to_string(fn_idx);
    YulBlock body{.src = "100:2400:0", .nativeSrc = std::nullopt, .statements = {}};

    // 1. YulVariableDeclaration (null initializer)
    body.statements.push_back(YulStatement{YulVariableDeclaration{
        .src = "110:12:0",
        .nativeSrc = std::nullopt,
        .variables = std::vector<YulTypedName>{make_typed("acc_" + tag, "114:6:0")},
        .value = Nullable<YulExpression>{std::nullopt},
    }});

    // 2. YulVariableDeclaration (deep nested YulFunctionCall expression)
    std::vector<YulExpression> mul_args;
    mul_args.push_back(make_call(
        "sload",
        {make_call("keccak256", {make_num_lit("0", "120:1:0"), make_num_lit("64", "122:2:0")},
                   "118:16:0")},
        "116:22:0"));
    mul_args.push_back(make_id_expr("amount", "140:6:0"));
    body.statements.push_back(YulStatement{YulVariableDeclaration{
        .src = "125:48:0",
        .nativeSrc = std::nullopt,
        .variables = std::vector<YulTypedName>{make_typed("scaled", "129:6:0")},
        .value = Nullable<YulExpression>{make_call("checked_mul_uint256", std::move(mul_args), "138:35:0")},
    }});

    // 3. YulIf + YulLeave
    YulBlock leave_blk{.src = "180:20:0", .nativeSrc = std::nullopt, .statements = {}};
    leave_blk.statements.push_back(YulStatement{YulLeave{.src = "184:5:0", .nativeSrc = std::nullopt}});
    body.statements.push_back(YulStatement{YulIf{
        .src = "175:30:0",
        .nativeSrc = std::nullopt,
        .condition = make_call("iszero", {make_id_expr("scaled", "182:6:0")}, "178:14:0"),
        .body = std::move(leave_blk),
    }});

    // 4. YulAssignment
    body.statements.push_back(YulStatement{YulAssignment{
        .src = "210:28:0",
        .nativeSrc = std::nullopt,
        .variableNames = std::vector<YulIdentifier>{make_id("acc_" + tag, "210:6:0")},
        .value = Nullable<YulExpression>{
            make_call("add", {make_id_expr("scaled", "220:6:0"), make_num_lit("1", "228:1:0")}, "217:15:0")},
    }});

    // 5. YulSwitch with 3 literal cases + default
    std::vector<YulCase> cases;
    for (int c = 0; c < 3; ++c) {
      YulBlock cblk{.src = "260:40:0", .nativeSrc = std::nullopt, .statements = {}};
      cblk.statements.push_back(YulStatement{YulExpressionStatement{
          .src = "264:32:0",
          .nativeSrc = std::nullopt,
          .expression = make_call(
              "mstore",
              {make_num_lit(std::to_string(c * 32), "271:2:0"),
               make_str_lit("evt_" + tag + "_" + std::to_string(c), "657674", "275:8:0")},
              "264:32:0"),
      }});
      cases.push_back(YulCase{
          .src = "250:55:0",
          .nativeSrc = std::nullopt,
          .value = YulLiteral{
              .src = "255:4:0",
              .nativeSrc = std::nullopt,
              .kind = rfl::Literal<"number", "bool", "string">::make<"number">(),
              .type = "",
              .value = std::to_string(c),
              .hexValue = std::nullopt,
          },
          .body = std::move(cblk),
      });
    }
    {
      YulBlock dblk{.src = "420:30:0", .nativeSrc = std::nullopt, .statements = {}};
      dblk.statements.push_back(YulStatement{YulExpressionStatement{
          .src = "424:20:0",
          .nativeSrc = std::nullopt,
          .expression = make_call("revert", {make_num_lit("0", "431:1:0"), make_num_lit("0", "434:1:0")}, "424:12:0"),
      }});
      cases.push_back(YulCase{
          .src = "410:42:0",
          .nativeSrc = std::nullopt,
          .value = rfl::Literal<"default">::make<"default">(),
          .body = std::move(dblk),
      });
    }
    body.statements.push_back(YulStatement{YulSwitch{
        .src = "245:210:0",
        .nativeSrc = std::nullopt,
        .expression = make_call("shr", {make_num_lit("224", "252:3:0"), make_call("calldataload", {make_num_lit("0", "268:1:0")}, "257:15:0")}, "248:25:0"),
        .cases = std::move(cases),
    }});

    // 6. YulForLoop containing YulIf + YulContinue + YulBreak + nested YulBlock
    YulBlock pre{.src = "470:18:0", .nativeSrc = std::nullopt, .statements = {}};
    pre.statements.push_back(YulStatement{YulVariableDeclaration{
        .src = "472:12:0",
        .nativeSrc = std::nullopt,
        .variables = std::vector<YulTypedName>{make_typed("i", "476:1:0")},
        .value = Nullable<YulExpression>{make_num_lit("0", "481:1:0")},
    }});
    YulBlock post{.src = "500:18:0", .nativeSrc = std::nullopt, .statements = {}};
    post.statements.push_back(YulStatement{YulAssignment{
        .src = "502:14:0",
        .nativeSrc = std::nullopt,
        .variableNames = std::vector<YulIdentifier>{make_id("i", "502:1:0")},
        .value = Nullable<YulExpression>{
            make_call("add", {make_id_expr("i", "511:1:0"), make_num_lit("1", "514:1:0")}, "507:9:0")},
    }});
    YulBlock loop_body{.src = "520:140:0", .nativeSrc = std::nullopt, .statements = {}};
    {
      YulBlock cont_blk{.src = "530:14:0", .nativeSrc = std::nullopt, .statements = {}};
      cont_blk.statements.push_back(YulStatement{YulContinue{.src = "532:8:0", .nativeSrc = std::nullopt}});
      loop_body.statements.push_back(YulStatement{YulIf{
          .src = "524:25:0",
          .nativeSrc = std::nullopt,
          .condition = make_call("eq", {make_id_expr("i", "530:1:0"), make_num_lit("2", "533:1:0")}, "527:8:0"),
          .body = std::move(cont_blk),
      }});
    }
    {
      YulBlock brk_blk{.src = "560:12:0", .nativeSrc = std::nullopt, .statements = {}};
      brk_blk.statements.push_back(YulStatement{YulBreak{.src = "562:5:0", .nativeSrc = std::nullopt}});
      loop_body.statements.push_back(YulStatement{YulIf{
          .src = "552:24:0",
          .nativeSrc = std::nullopt,
          .condition = make_call("gt", {make_id_expr("i", "558:1:0"), make_num_lit("8", "561:1:0")}, "555:8:0"),
          .body = std::move(brk_blk),
      }});
    }
    {
      YulBlock inner_blk{.src = "585:50:0", .nativeSrc = std::nullopt, .statements = {}};
      inner_blk.statements.push_back(YulStatement{YulExpressionStatement{
          .src = "590:40:0",
          .nativeSrc = std::nullopt,
          .expression = make_call(
              "sstore",
              {make_call("add", {make_id_expr("slot", "601:4:0"), make_id_expr("i", "607:1:0")}, "597:12:0"),
               make_id_expr("acc_" + tag, "611:6:0")},
              "590:30:0"),
      }});
      loop_body.statements.push_back(YulStatement{std::move(inner_blk)});
    }
    body.statements.push_back(YulStatement{YulForLoop{
        .src = "465:200:0",
        .nativeSrc = std::nullopt,
        .pre = std::move(pre),
        .condition = make_call("lt", {make_id_expr("i", "492:1:0"), make_num_lit("16", "495:2:0")}, "489:9:0"),
        .post = std::move(post),
        .body = std::move(loop_body),
    }});

    root.statements.push_back(YulStatement{YulFunctionDefinition{
        .src = "80:620:0",
        .nativeSrc = std::nullopt,
        .name = "transfer_helper_" + tag,
        .parameters = std::vector<YulTypedName>{
            make_typed("slot", "96:4:0"),
            make_typed("amount", "102:6:0"),
        },
        .returnVariables = std::vector<YulTypedName>{
            make_typed("result", "114:6:0"),
        },
        .body = std::move(body),
    }});
  }
  return root;
}

struct SolidityFixtures {
  YulBlock ast_obj;
  std::string ast_json;
};

SolidityFixtures g_sol;

}  // namespace

void init_solidity(const SuitePaths&) {
  g_sol.ast_obj = make_yul_contract_ast();
  g_sol.ast_json = rfl::json::write(g_sol.ast_obj);
  auto re = rfl::json::read<YulBlock>(g_sol.ast_json);
  if (!re) {
    throw std::runtime_error("solidity YulBlock read failed: " + re.error().what());
  }
  if (re->statements.size() != 12) {
    throw std::runtime_error("solidity YulBlock statement count mismatch");
  }
  const std::string re_ser = rfl::json::write(*re);
  if (re_ser != g_sol.ast_json) {
    throw std::runtime_error("solidity YulBlock canonical re-serialization drift");
  }
  const std::string hash = fnv1a_64_hex(g_sol.ast_json);

  add_case("solidity_yul_ast_read", "guinea-pig", "solidity", "read",
           static_cast<double>(g_sol.ast_json.size()), hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r = rfl::json::read<YulBlock>(g_sol.ast_json);
               sink += r->statements.size();
             }
             return sink;
           });

  add_case("solidity_yul_ast_write", "guinea-pig", "solidity", "write",
           static_cast<double>(g_sol.ast_json.size()), hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto s = rfl::json::write(g_sol.ast_obj);
               sink += s.size();
             }
             return sink;
           });
}

}  // namespace json_guinea_pigs
