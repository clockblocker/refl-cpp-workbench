#include <gtest/gtest.h>

#include <rfl.hpp>
#include <rfl/json.hpp>
#include <string>

namespace test_string_literal_char_pack_fold {

using ActionLiteral = rfl::Literal<
    "app.file.open", "app.file.save", "app.file.saveAs", "app.file.close",
    "app.file.export", "app.file.import", "app.file.recent", "app.file.quit",
    "app.edit.undo", "app.edit.redo", "app.edit.cut", "app.edit.copy",
    "app.edit.paste", "app.edit.delete", "app.edit.selectAll", "app.edit.find",
    "app.edit.replace", "app.edit.format", "app.view.zoomIn",
    "app.view.zoomOut", "app.view.resetZoom", "app.view.toggleSidebar",
    "app.view.toggleStatusBar", "app.view.toggleFullscreen",
    "app.view.splitHorizontal", "app.view.splitVertical", "app.view.nextTab",
    "app.view.prevTab", "app.nav.back", "app.nav.forward", "app.nav.goToLine",
    "app.nav.goToSymbol", "app.nav.goToDefinition", "app.nav.findReferences",
    "app.run.start", "app.run.stop", "app.run.restart", "app.run.pause",
    "app.run.stepOver", "app.run.stepInto", "app.run.stepOut",
    "app.tools.settings", "app.tools.extensions", "app.tools.terminal",
    "app.tools.console", "app.tools.profiler", "app.tools.inspector",
    "app.help.docs", "app.help.shortcuts", "app.help.about",
    "ui.panel.events.show", "ui.panel.events.hide", "ui.panel.events.clear",
    "ui.panel.metrics.show", "ui.panel.metrics.hide", "ui.panel.logs.show",
    "ui.panel.logs.hide", "ui.panel.logs.filter", "ui.panel.trace.show",
    "ui.panel.trace.export">;

template <rfl::internal::StringLiteral Name, class T>
struct NamedAlias {
  using ReflectionType = T;
  T value{};
  const T& reflection() const { return value; }
};

struct MenuCommand {
  NamedAlias<"MenuAction", ActionLiteral> action;
};

enum class SampleEnum { Alpha, Beta, Gamma };

TEST(json, test_long_type_name_no_bracket_depth_overflow) {
  constexpr auto full_name =
      rfl::internal::get_type_name<NamedAlias<"MenuAction", ActionLiteral>>();
  EXPECT_GT(full_name.string_view().size(), 256u);

  const auto schema = rfl::json::to_schema<MenuCommand>();
  EXPECT_NE(schema.find("ui.panel.events.show"), std::string::npos);

  const MenuCommand cmd{
      .action = {ActionLiteral::from_name<"ui.panel.events.show">()}};
  const auto serialized = rfl::json::write(cmd);
  const auto parsed = rfl::json::read<MenuCommand>(serialized);
  ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
  EXPECT_EQ(parsed->action.value.str(), "ui.panel.events.show");
}

TEST(json, test_remove_namespaces_and_enum_names) {
  constexpr auto stripped =
      rfl::internal::remove_namespaces<rfl::internal::StringLiteral("a::b::c::Widget")>();
  static_assert(stripped.string_view() == "Widget");

  constexpr auto plain =
      rfl::internal::remove_namespaces<rfl::internal::StringLiteral("Widget")>();
  static_assert(plain.string_view() == "Widget");

  constexpr auto names =
      rfl::internal::enums::cpp20::get_enum_names<SampleEnum>();
  static_assert(decltype(names)::Literal::size() == 3);
  EXPECT_EQ(rfl::enum_to_string(SampleEnum::Beta), "Beta");
}

}  // namespace test_string_literal_char_pack_fold
