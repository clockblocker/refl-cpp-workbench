#include <cstdint>
#include <iostream>
#include <map>
#include <memory>
#include <optional>
#include <rfl.hpp>
#include <rfl/parsing/NamedTupleParser.hpp>
#include <rfl/parsing/Parser.hpp>
#include <rfl/parsing/TableStructParser.hpp>
#include <stdexcept>
#include <string>
#include <string_view>
#include <type_traits>
#include <utility>
#include <variant>
#include <vector>

#include "oracle_types.hpp"

// ============================================================================
// Minimal RetroPlug-style External Custom Reader/Writer Backend
//
// Characteristics of a realistic third-party external format:
//   - Does NOT define `UnsizedObjectReader` (tests `SizedTableViewReader` path)
//   - Does NOT mark `read_object` `noexcept` (IsReader does not require noexcept)
//   - Calls `_object_reader.read(std::string_view, InputVarType)`
//   - Uses `rfl::parsing::Parser<MiniReader, MiniWriter, T, ProcessorsType>`
// ============================================================================

namespace wb_contract {

struct MiniVal;
using MiniArray = std::vector<MiniVal>;
using MiniObject = std::vector<std::pair<std::string, MiniVal>>;

struct MiniVal {
  std::variant<std::monostate, bool, int64_t, uint64_t, double, std::string,
               MiniArray, MiniObject>
      data;

  MiniVal() : data(std::monostate{}) {}
  explicit MiniVal(bool b) : data(b) {}
  explicit MiniVal(int64_t v) : data(v) {}
  explicit MiniVal(uint64_t v) : data(v) {}
  explicit MiniVal(double v) : data(v) {}
  explicit MiniVal(std::string v) : data(std::move(v)) {}
  explicit MiniVal(MiniArray v) : data(std::move(v)) {}
  explicit MiniVal(MiniObject v) : data(std::move(v)) {}
};

// Note: Deliberately NO `using UnsizedObjectReader = void;`!
struct MiniReader {
  using InputArrayType = const MiniArray*;
  using InputObjectType = const MiniObject*;
  using InputVarType = const MiniVal*;

  template <class T>
  static constexpr bool has_custom_constructor = false;

  bool is_empty(const InputVarType _var) const noexcept {
    return !_var || std::holds_alternative<std::monostate>(_var->data);
  }

  template <class T>
  rfl::Result<T> to_basic_type(const InputVarType _var) const noexcept {
    if (!_var) return rfl::error("null var");
    if constexpr (std::is_same_v<std::remove_cvref_t<T>, std::string>) {
      if (auto* p = std::get_if<std::string>(&_var->data)) return *p;
      return rfl::error("not a string");
    } else if constexpr (std::is_same_v<std::remove_cvref_t<T>, bool>) {
      if (auto* p = std::get_if<bool>(&_var->data)) return *p;
      return rfl::error("not a bool");
    } else if constexpr (std::is_floating_point_v<std::remove_cvref_t<T>>) {
      if (auto* p = std::get_if<double>(&_var->data)) return static_cast<T>(*p);
      if (auto* p = std::get_if<int64_t>(&_var->data)) return static_cast<T>(*p);
      return rfl::error("not a float");
    } else if constexpr (std::is_unsigned_v<std::remove_cvref_t<T>>) {
      if (auto* p = std::get_if<uint64_t>(&_var->data)) return static_cast<T>(*p);
      if (auto* p = std::get_if<int64_t>(&_var->data); p && *p >= 0) {
        return static_cast<T>(*p);
      }
      return rfl::error("not a uint");
    } else if constexpr (std::is_integral_v<std::remove_cvref_t<T>>) {
      if (auto* p = std::get_if<int64_t>(&_var->data)) return static_cast<T>(*p);
      return rfl::error("not an int");
    } else {
      return rfl::error("unsupported basic type");
    }
  }

  rfl::Result<InputArrayType> to_array(const InputVarType _var) const noexcept {
    if (_var) {
      if (auto* p = std::get_if<MiniArray>(&_var->data)) return p;
    }
    return rfl::error("not an array");
  }

  rfl::Result<InputObjectType> to_object(const InputVarType _var) const noexcept {
    if (_var) {
      if (auto* p = std::get_if<MiniObject>(&_var->data)) return p;
    }
    return rfl::error("not an object");
  }

  rfl::Result<InputVarType> get_field_from_array(
      const size_t _idx, const InputArrayType _arr) const noexcept {
    if (!_arr || _idx >= _arr->size()) return rfl::error("index out of bounds");
    return &(*_arr)[_idx];
  }

  rfl::Result<InputVarType> get_field_from_object(
      const std::string& _name, const InputObjectType _obj) const noexcept {
    if (_obj) {
      for (const auto& [k, v] : *_obj) {
        if (k == _name) return &v;
      }
    }
    return rfl::error("missing field: " + _name);
  }

  template <class ArrayReader>
  std::optional<rfl::Error> read_array(const ArrayReader& _array_reader,
                                       const InputArrayType _arr) const {
    for (const auto& elem : *_arr) {
      if (auto err = _array_reader.read(&elem)) return err;
    }
    return std::nullopt;
  }

  // Deliberately non-noexcept (permitted by IsReader concept!)
  template <class ObjectReader>
  std::optional<rfl::Error> read_object(const ObjectReader& _object_reader,
                                        const InputObjectType _obj) const {
    for (const auto& [k, v] : *_obj) {
      _object_reader.read(std::string_view(k), &v);
    }
    return std::nullopt;
  }

  template <class T>
  rfl::Result<T> use_custom_constructor(const InputVarType) const noexcept {
    return rfl::error("no custom constructor");
  }
};

struct MiniWriter {
  using OutputArrayType = MiniArray*;
  using OutputObjectType = MiniObject*;
  using OutputVarType = MiniVal*;

  mutable MiniVal root;

  OutputArrayType array_as_root(const size_t) const {
    root.data = MiniArray{};
    return &std::get<MiniArray>(root.data);
  }

  OutputObjectType object_as_root(const size_t) const {
    root.data = MiniObject{};
    return &std::get<MiniObject>(root.data);
  }

  OutputVarType null_as_root() const {
    root.data = std::monostate{};
    return &root;
  }

  template <class T>
  static MiniVal make_basic(const T& _val) {
    if constexpr (std::is_same_v<std::remove_cvref_t<T>, std::string>) {
      return MiniVal(_val);
    } else if constexpr (std::is_same_v<std::remove_cvref_t<T>, bool>) {
      return MiniVal(_val);
    } else if constexpr (std::is_floating_point_v<std::remove_cvref_t<T>>) {
      return MiniVal(static_cast<double>(_val));
    } else if constexpr (std::is_unsigned_v<std::remove_cvref_t<T>>) {
      return MiniVal(static_cast<uint64_t>(_val));
    } else if constexpr (std::is_integral_v<std::remove_cvref_t<T>>) {
      return MiniVal(static_cast<int64_t>(_val));
    } else {
      return MiniVal(std::string("<unsupported>"));
    }
  }

  template <class T>
  OutputVarType value_as_root(const T& _var) const {
    root = make_basic(_var);
    return &root;
  }

  OutputArrayType add_array_to_array(const size_t,
                                     OutputArrayType* _parent) const {
    (*_parent)->emplace_back(MiniArray{});
    return &std::get<MiniArray>((*_parent)->back().data);
  }

  OutputObjectType add_object_to_array(const size_t,
                                       OutputArrayType* _parent) const {
    (*_parent)->emplace_back(MiniObject{});
    return &std::get<MiniObject>((*_parent)->back().data);
  }

  OutputArrayType add_array_to_object(const std::string_view& _name,
                                      const size_t,
                                      OutputObjectType* _parent) const {
    (*_parent)->emplace_back(std::string(_name), MiniVal(MiniArray{}));
    return &std::get<MiniArray>((*_parent)->back().second.data);
  }

  OutputObjectType add_object_to_object(const std::string_view& _name,
                                        const size_t,
                                        OutputObjectType* _parent) const {
    (*_parent)->emplace_back(std::string(_name), MiniVal(MiniObject{}));
    return &std::get<MiniObject>((*_parent)->back().second.data);
  }

  template <class T>
  OutputVarType add_value_to_array(const T& _var,
                                   OutputArrayType* _parent) const {
    (*_parent)->push_back(make_basic(_var));
    return &(*_parent)->back();
  }

  template <class T>
  OutputVarType add_value_to_object(const std::string_view& _name,
                                    const T& _var,
                                    OutputObjectType* _parent) const {
    (*_parent)->emplace_back(std::string(_name), make_basic(_var));
    return &(*_parent)->back().second;
  }

  OutputVarType add_null_to_array(OutputArrayType* _parent) const {
    (*_parent)->emplace_back();
    return &(*_parent)->back();
  }

  OutputVarType add_null_to_object(const std::string_view& _name,
                                   OutputObjectType* _parent) const {
    (*_parent)->emplace_back(std::string(_name), MiniVal{});
    return &(*_parent)->back().second;
  }

  void end_array(OutputArrayType*) const {}
  void end_object(OutputObjectType*) const {}
};

// ============================================================================
// Test 2: Positional / ObjectReader::size() inspecting custom Reader
// (simulates binary/positional third-party formats relying on ObjectReader::size())
// ============================================================================
struct PositionalMiniReader : public MiniReader {
  mutable std::size_t last_seen_compile_time_size = 0;

  template <class ObjectReader>
  std::optional<rfl::Error> read_object(const ObjectReader& _object_reader,
                                        const InputObjectType _obj) const {
    constexpr std::size_t kSize = ObjectReader::size();
    last_seen_compile_time_size = kSize;
    for (std::size_t i = 0; i < _obj->size() && i < kSize; ++i) {
      _object_reader.read(static_cast<int>(i), &(*_obj)[i].second);
    }
    return std::nullopt;
  }
};

// ============================================================================
// Test 3: ObjectReader::ViewType introspection probe
// (tests whether a third-party Reader that inspects ObjectReader::ViewType
//  sees ViewType on SizedTableViewReader)
// ============================================================================
struct ViewTypeProbeReader : public MiniReader {
  mutable bool saw_view_type = false;
  mutable bool saw_field_names = false;
  mutable bool saw_size = false;

  template <class ObjectReader>
  std::optional<rfl::Error> read_object(const ObjectReader& _object_reader,
                                        const InputObjectType _obj) const {
    saw_view_type = requires { typename std::remove_cvref_t<ObjectReader>::ViewType; };
    saw_field_names = requires { _object_reader.field_names(); };
    saw_size = requires { std::remove_cvref_t<ObjectReader>::size(); };
    for (const auto& [k, v] : *_obj) {
      _object_reader.read(std::string_view(k), &v);
    }
    return std::nullopt;
  }
};

// ============================================================================
// Test 1h: External Reader/Writer WITHOUT HasNamedTupleFormatPolicy
// (custom Parser<R, W, NamedTuple<...>> by composition, does NOT expose
//  ignore_empty_containers_ / all_required_ / no_field_names_)
// Verifies clean fallback to NamedTupleParser without breaking external formats.
// ============================================================================
struct NoPolicyMiniReader : public MiniReader {};
struct NoPolicyMiniWriter : public MiniWriter {};

// ============================================================================
// Test 4: Custom NamedTupleParser Subclass Override Probe
// Simulates a downstream consumer (like sqlgen or custom RPC/DB format) that
// specializes Parser<MyR, MyW, NamedTuple<FieldTypes...>, ProcessorsType> by
// inheriting from NamedTupleParser and overriding read_view / write / to_schema!
// ============================================================================
struct SubclassNTReader : public MiniReader {};
struct SubclassNTWriter : public MiniWriter {};

struct SubclassCounters {
  static inline int read_view_calls = 0;
  static inline int read_default_calls = 0;
  static inline int write_calls = 0;
  static inline int to_schema_calls = 0;

  static void reset() {
    read_view_calls = 0;
    read_default_calls = 0;
    write_calls = 0;
    to_schema_calls = 0;
  }
};

}  // namespace wb_contract

namespace rfl::parsing {

template <class... FieldTypes, class ProcessorsType>
  requires AreReaderAndWriter<wb_contract::NoPolicyMiniReader,
                              wb_contract::NoPolicyMiniWriter,
                              NamedTuple<FieldTypes...>>
struct Parser<wb_contract::NoPolicyMiniReader, wb_contract::NoPolicyMiniWriter,
              NamedTuple<FieldTypes...>, ProcessorsType> {
 private:
  using Impl = NamedTupleParser<
      wb_contract::NoPolicyMiniReader, wb_contract::NoPolicyMiniWriter,
      /*_ignore_empty_containers=*/false,
      /*_all_required=*/internal::no_optionals_v<ProcessorsType>,
      /*_no_field_names=*/internal::no_field_names_v<ProcessorsType>,
      ProcessorsType, FieldTypes...>;

 public:
  using InputVarType = typename wb_contract::NoPolicyMiniReader::InputVarType;

  static Result<NamedTuple<FieldTypes...>> read(
      const wb_contract::NoPolicyMiniReader& _r,
      const InputVarType& _var) noexcept {
    return Impl::read(_r, _var);
  }

  static auto read_view(const wb_contract::NoPolicyMiniReader& _r,
                        const InputVarType& _var,
                        NamedTuple<FieldTypes...>* _view,
                        const bool _value_initialize_default_vals = false) {
    return Impl::read_view(_r, _var, _view, _value_initialize_default_vals);
  }

  static std::optional<Error> read_view_with_default(
      const wb_contract::NoPolicyMiniReader& _r, const InputVarType& _var,
      NamedTuple<FieldTypes...>* _view) noexcept {
    return Impl::read_view_with_default(_r, _var, _view);
  }

  template <class P>
  static void write(const wb_contract::NoPolicyMiniWriter& _w,
                    const NamedTuple<FieldTypes...>& _tup, const P& _parent) {
    Impl::write(_w, _tup, _parent);
  }

  template <typename View = void>
  static schema::Type to_schema(
      std::map<std::string, schema::Type>* _definitions, View* _view = nullptr,
      const std::span<const FieldMeta> _field_meta = {},
      const std::span<const std::string_view> _raw_names = {}) noexcept {
    return Impl::to_schema(_definitions, _view, _field_meta, _raw_names);
  }
};

template <class... FieldTypes, class ProcessorsType>
  requires AreReaderAndWriter<wb_contract::SubclassNTReader,
                              wb_contract::SubclassNTWriter,
                              NamedTuple<FieldTypes...>>
struct Parser<wb_contract::SubclassNTReader, wb_contract::SubclassNTWriter,
              NamedTuple<FieldTypes...>, ProcessorsType>
    : public NamedTupleParser<
          wb_contract::SubclassNTReader, wb_contract::SubclassNTWriter,
          /*_ignore_empty_containers=*/false,
          /*_all_required=*/internal::no_optionals_v<ProcessorsType>,
          /*_no_field_names=*/internal::no_field_names_v<ProcessorsType>,
          ProcessorsType, FieldTypes...> {
  using Base = NamedTupleParser<
      wb_contract::SubclassNTReader, wb_contract::SubclassNTWriter, false,
      internal::no_optionals_v<ProcessorsType>,
      internal::no_field_names_v<ProcessorsType>, ProcessorsType,
      FieldTypes...>;
  using InputVarType = typename wb_contract::SubclassNTReader::InputVarType;

  static auto read_view(const wb_contract::SubclassNTReader& _r,
                        const InputVarType& _var,
                        NamedTuple<FieldTypes...>* _view,
                        const bool _value_initialize_default_vals = false) {
    ++wb_contract::SubclassCounters::read_view_calls;
    return Base::read_view(_r, _var, _view, _value_initialize_default_vals);
  }

  static std::optional<Error> read_view_with_default(
      const wb_contract::SubclassNTReader& _r, const InputVarType& _var,
      NamedTuple<FieldTypes...>* _view) noexcept {
    ++wb_contract::SubclassCounters::read_default_calls;
    return Base::read_view_with_default(_r, _var, _view);
  }

  template <class P>
  static void write(const wb_contract::SubclassNTWriter& _w,
                    const NamedTuple<FieldTypes...>& _tup, const P& _parent) {
    ++wb_contract::SubclassCounters::write_calls;
    Base::write(_w, _tup, _parent);
  }

  template <typename View = void>
  static schema::Type to_schema(
      std::map<std::string, schema::Type>* _definitions, View* _view = nullptr,
      const std::span<const FieldMeta> _field_meta = {},
      const std::span<const std::string_view> _raw_names = {}) noexcept {
    ++wb_contract::SubclassCounters::to_schema_calls;
    return Base::to_schema(_definitions, _view, _field_meta, _raw_names);
  }
};

}  // namespace rfl::parsing

namespace wb_contract {

struct Inner {
  int inner_x = 1;
  std::string inner_y = "y";
};

struct SamplePayload {
  int user_id = 42;
  std::string user_name = "alice";
  std::optional<int> opt_score = 100;
  rfl::Rename<"wire_flag", bool> flag = true;
  rfl::Flatten<Inner> flat = Inner{7, "flat"};
  std::vector<int> items = {1, 2, 3};
  wb_oracle::TrackedDC tracked = wb_oracle::TrackedDC{"trk"};
};

struct PayloadWithExtra {
  int base_id = 10;
  rfl::ExtraFields<int> extras = {};
};

struct PayloadWithConstThrow {
  const wb_oracle::ThrowingMoveObj c_field;
  int other = 5;
};

template <class R, class W, class T, class... Ps>
MiniVal custom_write(const T& obj) {
  W w;
  using ParentType = rfl::parsing::Parent<W>;
  rfl::parsing::Parser<R, W, T, rfl::Processors<Ps...>>::write(
      w, obj, typename ParentType::Root{});
  return std::move(w.root);
}

template <class R, class W, class T, class... Ps>
rfl::Result<T> custom_read(const R& r, const MiniVal& val) {
  return rfl::parsing::Parser<R, W, T, rfl::Processors<Ps...>>::read(r, &val);
}

}  // namespace wb_contract

int main() {
  using namespace wb_contract;

  int failures = 0;
  int warnings = 0;

  std::cout << "=== wb_custom_backend_contract ===\n";

  // Static contract assertions
  static_assert(rfl::parsing::IsReader<MiniReader, SamplePayload>);
  static_assert(rfl::parsing::IsWriter<MiniWriter, SamplePayload>);
  static_assert(!rfl::parsing::detail::ReaderSupportsUnsizedObjectReader<MiniReader>,
                "MiniReader must NOT define UnsizedObjectReader");
  constexpr bool mini_uses_table = rfl::parsing::can_use_table_struct_parser_v<
      MiniReader, MiniWriter, SamplePayload, rfl::Processors<>>;
  static_assert(!rfl::parsing::detail::HasNamedTupleFormatPolicy<
                    NoPolicyMiniReader, NoPolicyMiniWriter, rfl::Processors<>>,
                "NoPolicyMiniReader must NOT satisfy HasNamedTupleFormatPolicy");
  static_assert(!rfl::parsing::can_use_table_struct_parser_v<
                    NoPolicyMiniReader, NoPolicyMiniWriter, SamplePayload,
                    rfl::Processors<>>,
                "NoPolicyMiniReader must cleanly fall back to NamedTupleParser");
  std::cout << "[INFO] can_use_table_struct_parser_v<MiniReader, MiniWriter, SamplePayload> = "
            << (mini_uses_table ? "true" : "false") << "\n";
  std::cout << "[INFO] HasNamedTupleFormatPolicy<NoPolicyMiniReader, NoPolicyMiniWriter> = false (verified static_assert)\n";

  // --------------------------------------------------------------------------
  // Test 1: RetroPlug-style external Reader/Writer roundtrip & feature matrix
  // --------------------------------------------------------------------------
  {
    wb_oracle::LiveCounter::reset();
    MiniReader r;
    {
      SamplePayload orig{};
      const MiniVal encoded =
          custom_write<MiniReader, MiniWriter, SamplePayload>(orig);
      auto decoded = custom_read<MiniReader, MiniWriter, SamplePayload>(r, encoded);
      if (!decoded) {
        std::cout << "[FAIL] Test1 basic roundtrip failed: "
                  << decoded.error().what() << "\n";
        ++failures;
      } else if (decoded->user_id != 42 || decoded->user_name != "alice" ||
                 decoded->opt_score != 100 || decoded->flag.value() != true ||
                 decoded->flat.value_.inner_x != 7 ||
                 decoded->flat.value_.inner_y != "flat" ||
                 decoded->items.size() != 3 ||
                 decoded->tracked.value != "trk") {
        std::cout << "[FAIL] Test1 basic roundtrip value mismatch!\n";
        ++failures;
      } else {
        std::cout << "[PASS] Test1a: RetroPlug-style custom Reader/Writer basic roundtrip (SizedTableViewReader)\n";
      }

      // SnakeCaseToCamelCase + DefaultIfMissing
      const MiniVal camel_enc =
          custom_write<MiniReader, MiniWriter, SamplePayload,
                       rfl::SnakeCaseToCamelCase>(orig);
      auto camel_dec =
          custom_read<MiniReader, MiniWriter, SamplePayload,
                      rfl::SnakeCaseToCamelCase, rfl::DefaultIfMissing>(
              r, camel_enc);
      if (!camel_dec || camel_dec->user_name != "alice") {
        std::cout << "[FAIL] Test1b: SnakeCaseToCamelCase + DefaultIfMissing failed\n";
        ++failures;
      } else {
        std::cout << "[PASS] Test1b: SnakeCaseToCamelCase + DefaultIfMissing roundtrip\n";
      }

      // NoFieldNames
      const MiniVal nfn_enc =
          custom_write<MiniReader, MiniWriter, SamplePayload, rfl::NoFieldNames>(
              orig);
      auto nfn_dec =
          custom_read<MiniReader, MiniWriter, SamplePayload, rfl::NoFieldNames>(
              r, nfn_enc);
      if (!nfn_dec || nfn_dec->user_id != 42) {
        std::cout << "[FAIL] Test1c: NoFieldNames failed\n";
        ++failures;
      } else {
        std::cout << "[PASS] Test1c: NoFieldNames roundtrip\n";
      }

      // NoExtraFields rejection
      MiniVal with_extra = encoded;
      std::get<MiniObject>(with_extra.data)
          .emplace_back("unexpected_key", MiniVal(int64_t{99}));
      auto nef_dec =
          custom_read<MiniReader, MiniWriter, SamplePayload, rfl::NoExtraFields>(
              r, with_extra);
      if (nef_dec.has_value()) {
        std::cout << "[FAIL] Test1d: NoExtraFields should have rejected unexpected_key\n";
        ++failures;
      } else {
        std::cout << "[PASS] Test1d: NoExtraFields rejected extra key cleanly\n";
      }

      // ExtraFields roundtrip
      PayloadWithExtra pwe{};
      pwe.extras["k1"] = 111;
      pwe.extras["k2"] = 222;
      const MiniVal pwe_enc =
          custom_write<MiniReader, MiniWriter, PayloadWithExtra>(pwe);
      auto pwe_dec =
          custom_read<MiniReader, MiniWriter, PayloadWithExtra>(r, pwe_enc);
      if (!pwe_dec || pwe_dec->base_id != 10 || pwe_dec->extras.size() != 2) {
        std::cout << "[FAIL] Test1e: ExtraFields roundtrip failed\n";
        ++failures;
      } else {
        std::cout << "[PASS] Test1e: ExtraFields roundtrip\n";
      }

      // Error path with TrackedDC partial destruction
      MiniVal bad_obj(MiniObject{
          {"user_id", MiniVal(int64_t{1})},
          {"tracked", MiniVal(std::string("partial_alive"))},
          {"user_name", MiniVal(int64_t{9999})},  // type mismatch!
      });
      auto bad_dec = custom_read<MiniReader, MiniWriter, SamplePayload>(r, bad_obj);
      if (bad_dec.has_value()) {
        std::cout << "[FAIL] Test1f: Expected type mismatch error\n";
        ++failures;
      } else {
        std::cout << "[PASS] Test1f: Error path returned error cleanly\n";
      }
    }
    if (wb_oracle::LiveCounter::live.load() != 0 ||
        wb_oracle::LiveCounter::double_destroys.load() != 0) {
      std::cout << "[FAIL] Test1 lifetime leak/double-destroy: live="
                << wb_oracle::LiveCounter::live.load()
                << " dd=" << wb_oracle::LiveCounter::double_destroys.load()
                << "\n";
      ++failures;
    } else {
      std::cout << "[PASS] Test1g: TrackedDC lifetime invariant (live=0, dd=0, constructed="
                << wb_oracle::LiveCounter::constructed.load() << ")\n";
    }

    // Test 1h: NoPolicyMiniReader/NoPolicyMiniWriter (without HasNamedTupleFormatPolicy)
    {
      wb_oracle::LiveCounter::reset();
      NoPolicyMiniReader npr;
      {
        SamplePayload orig{};
        const MiniVal np_enc =
            custom_write<NoPolicyMiniReader, NoPolicyMiniWriter, SamplePayload>(orig);
        auto np_dec =
            custom_read<NoPolicyMiniReader, NoPolicyMiniWriter, SamplePayload>(npr, np_enc);
        auto np_def =
            custom_read<NoPolicyMiniReader, NoPolicyMiniWriter, SamplePayload,
                        rfl::DefaultIfMissing>(npr, np_enc);
        if (!np_dec || !np_def || np_dec->user_id != 42 ||
            np_dec->flat.value_.inner_x != 7 || np_dec->tracked.value != "trk") {
          std::cout << "[FAIL] Test1h: NoPolicyMiniReader (without HasNamedTupleFormatPolicy) roundtrip failed\n";
          ++failures;
        } else {
          std::cout << "[PASS] Test1h: External Reader/Writer without HasNamedTupleFormatPolicy falls back cleanly to NamedTupleParser\n";
        }
      }
      if (wb_oracle::LiveCounter::live.load() != 0 ||
          wb_oracle::LiveCounter::double_destroys.load() != 0) {
        std::cout << "[FAIL] Test1h: lifetime leak/double-destroy\n";
        ++failures;
      }
    }
  }

  // --------------------------------------------------------------------------
  // Test 2: Positional / ObjectReader::size() custom Reader
  // --------------------------------------------------------------------------
  {
    wb_oracle::LiveCounter::reset();
    PositionalMiniReader pr;
    {
      SamplePayload orig{};
      const MiniVal encoded =
          custom_write<PositionalMiniReader, MiniWriter, SamplePayload>(orig);
      auto decoded =
          custom_read<PositionalMiniReader, MiniWriter, SamplePayload>(pr,
                                                                       encoded);
      if (!decoded || pr.last_seen_compile_time_size != 8 ||
          decoded->user_id != 42 || decoded->tracked.value != "trk") {
        std::cout << "[FAIL] Test2: Positional SizedTableViewReader::size() failed (size="
                  << pr.last_seen_compile_time_size << ")\n";
        ++failures;
      } else {
        std::cout << "[PASS] Test2: Positional Reader saw SizedTableViewReader::size() == 8 and decoded cleanly\n";
      }
    }
    if (wb_oracle::LiveCounter::live.load() != 0) {
      std::cout << "[FAIL] Test2: lifetime leak\n";
      ++failures;
    }
  }

  // --------------------------------------------------------------------------
  // Test 3: ObjectReader::ViewType introspection probe
  // --------------------------------------------------------------------------
  {
    ViewTypeProbeReader vpr;
    SamplePayload orig{};
    const MiniVal encoded =
        custom_write<ViewTypeProbeReader, MiniWriter, SamplePayload>(orig);
    auto decoded =
        custom_read<ViewTypeProbeReader, MiniWriter, SamplePayload>(vpr,
                                                                    encoded);
    std::cout << "[FINDING] Test3 ObjectReader traits passed to external Reader: "
              << "has_ViewType=" << (vpr.saw_view_type ? "true" : "false")
              << ", has_field_names=" << (vpr.saw_field_names ? "true" : "false")
              << ", has_size=" << (vpr.saw_size ? "true" : "false") << "\n";
    if (!vpr.saw_view_type) {
      std::cout << "  -> CONTRACT RISK: External readers reflecting on `ObjectReader::ViewType` "
                   "will NOT see ViewType on SizedTableViewReader (must use `field_names()` or disable TableStructParser).\n";
      ++warnings;
    }
    if (!decoded) {
      ++failures;
    }
  }

  // --------------------------------------------------------------------------
  // Test 4: Custom NamedTupleParser subclass override silent-bypass probe!
  // --------------------------------------------------------------------------
  {
    SubclassCounters::reset();
    SubclassNTReader sr;
    SamplePayload orig{};
    const MiniVal encoded =
        custom_write<SubclassNTReader, SubclassNTWriter, SamplePayload>(orig);
    auto dec1 =
        custom_read<SubclassNTReader, SubclassNTWriter, SamplePayload>(sr,
                                                                       encoded);
    auto dec2 = custom_read<SubclassNTReader, SubclassNTWriter, SamplePayload,
                            rfl::DefaultIfMissing>(sr, encoded);
    std::map<std::string, rfl::parsing::schema::Type> defs;
    (void)rfl::parsing::Parser<SubclassNTReader, SubclassNTWriter,
                               SamplePayload, rfl::Processors<>>::to_schema(&defs);

    std::cout << "[FINDING] Test4 Custom NamedTupleParser subclass override call counts: "
              << "write=" << SubclassCounters::write_calls
              << ", read_view=" << SubclassCounters::read_view_calls
              << ", read_view_with_default=" << SubclassCounters::read_default_calls
              << ", to_schema=" << SubclassCounters::to_schema_calls << "\n";
    if (SubclassCounters::write_calls == 0 ||
        SubclassCounters::read_view_calls == 0 ||
        SubclassCounters::read_default_calls == 0 ||
        SubclassCounters::to_schema_calls == 0) {
      std::cout << "  -> SILENT BYPASS DETECTED! `HasNamedTupleFormatPolicy` matched the "
                   "inherited NamedTupleParser policy booleans and bypassed ALL custom "
                   "Parser<R,W,NamedTuple<...>> overrides via TableStructParser!\n";
      ++warnings;
    } else {
      std::cout << "[PASS] Test4: Subclass overrides were invoked\n";
    }
    if (!dec1 || !dec2) ++failures;
  }

  // --------------------------------------------------------------------------
  // Test 5: Live Double-Destroy UB Probe on TableStructParser::read_with_default
  //         when a non-noexcept Reader parses a `const` field with throwing move ctor!
  // --------------------------------------------------------------------------
  {
    MiniReader r;
    MiniVal input(MiniObject{
        {"c_field", MiniVal(std::string("__THROW_MOVE__"))},
        {"other", MiniVal(int64_t{99})},
    });

    // Compile-time check: TableStructParser::read_with_default is NOT noexcept!
    constexpr bool table_rwd_noexcept =
        noexcept(rfl::parsing::TableStructParser<
                 MiniReader, MiniWriter, PayloadWithConstThrow,
                 rfl::Processors<rfl::DefaultIfMissing>>::
                     read_with_default(std::declval<const MiniReader&>(),
                                       std::declval<const MiniVal*>(),
                                       std::declval<PayloadWithConstThrow*>()));
    std::cout << "[FINDING] Test5 noexcept(TableStructParser::read_with_default) = "
              << (table_rwd_noexcept ? "true" : "false") << "\n";

    // First dry-run without throwing to learn which move # happens inside
    // `detail::move_assign_field`'s placement-new (vs inside Result<T> return).
    wb_oracle::ThrowingMoveObj::reset();
    int64_t total_moves = 0;
    {
      auto dry = custom_read<MiniReader, MiniWriter, PayloadWithConstThrow,
                             rfl::DefaultIfMissing>(r, input);
      total_moves = wb_oracle::ThrowingMoveObj::move_calls.load();
      (void)dry;
    }
    std::cout << "[INFO] Test5 dry-run move_calls=" << total_moves
              << " (last move before return is move_assign_field placement-new)\n";

    // Now throw specifically on the placement-new move inside move_assign_field!
    // (In Parser_default::read_struct_with_default, `return t;` is the final move
    //  if NRVO doesn't elide, or `move_assign_field` is move #total_moves if NRVO applies.
    //  Let's inspect: on Clang -O1, NRVO applies to `return t;`, or `move_assign_field` is
    //  the move right after Parser::read returns Result<ThrowingMoveObj>.)
    // Actually: measure move count during just `Parser<...>::read(r, &field_val)` vs full struct!
    wb_oracle::ThrowingMoveObj::reset();
    int64_t field_read_moves = 0;
    {
      MiniVal fv(std::string("__THROW_MOVE__"));
      auto fr = rfl::parsing::Parser<MiniReader, MiniWriter,
                                     wb_oracle::ThrowingMoveObj,
                                     rfl::Processors<rfl::DefaultIfMissing>>::read(r, &fv);
      field_read_moves = wb_oracle::ThrowingMoveObj::move_calls.load();
      (void)fr;
    }
    const int64_t target_move = field_read_moves + 1;
    std::cout << "[INFO] Test5 field_read_moves=" << field_read_moves
              << " -> arming throw on move #" << target_move
              << " (exact placement-new inside detail::move_assign_field)\n";

    wb_oracle::ThrowingMoveObj::reset();
    wb_oracle::ThrowingMoveObj::throw_on_move_call.store(target_move);
    {
      auto res = custom_read<MiniReader, MiniWriter, PayloadWithConstThrow,
                             rfl::DefaultIfMissing>(r, input);
      std::cout << "[FINDING] Test5 result.has_value()="
                << (res.has_value() ? "true" : "false")
                << " error=\"" << (res ? "" : res.error().what()) << "\"\n";
    }

    const int64_t dd = wb_oracle::ThrowingMoveObj::double_destroys.load();
    const int64_t live = wb_oracle::ThrowingMoveObj::live.load();
    std::cout << "[FINDING] Test5 ThrowingMoveObj: double_destroys=" << dd
              << ", live=" << live << "\n";
    if (dd > 0 || live != 0) {
      std::cout << "  -> CONFIRMED LIVE DOUBLE-DESTROY UB! Because TableStructParser::read_with_default "
                   "is missing `noexcept`, throwing inside placement-new after `std::destroy_at(ptr)` "
                   "unwound into `Parser_default::read_struct_with_default`'s catch and ~PayloadWithConstThrow() "
                   "destroyed the already-destroyed `const` field a second time!\n";
      ++warnings;
    }
  }

  std::cout << "\n=== wb_custom_backend_contract Summary ===\n";
  std::cout << "hard_failures: " << failures << "\n";
  std::cout << "contract_findings_warnings: " << warnings << "\n";
  return failures == 0 ? 0 : 1;
}
