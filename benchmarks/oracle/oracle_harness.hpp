#ifndef WORKBENCH_ORACLE_HARNESS_HPP_
#define WORKBENCH_ORACLE_HARNESS_HPP_

#include <cstdlib>
#include <iostream>
#include <optional>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <rfl/parsing/NamedTupleParser.hpp>
#include <rfl/parsing/TableStructParser.hpp>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <type_traits>
#include <utility>
#include <vector>

#include "oracle_types.hpp"

namespace wb_oracle {

// ============================================================================
// ForceNTReader / ForceNTWriter:
// Identical JSON (yyjson) reader & writer semantics to rfl::json::Reader and
// rfl::json::Writer, EXCEPT Parser<ForceNTReader, ForceNTWriter, NamedTuple<...>>
// wraps NamedTupleParser by composition and does NOT expose the 3 static
// constexpr policy booleans (ignore_empty_containers_, all_required_,
// no_field_names_).
//
// Therefore HasNamedTupleFormatPolicy<ForceNTReader, ForceNTWriter, Ps> is
// guaranteed FALSE at EVERY nesting depth, forcing 100% of structs (root AND
// nested aggregates) down the NamedTupleParser path while rfl::json::Reader/
// Writer runs TableStructParser at every eligible level!
// ============================================================================

struct ForceNTReader : public rfl::json::Reader {};
struct ForceNTWriter : public rfl::json::Writer {};

}  // namespace wb_oracle

namespace rfl::parsing {

template <class... FieldTypes, class ProcessorsType>
  requires AreReaderAndWriter<wb_oracle::ForceNTReader,
                              wb_oracle::ForceNTWriter,
                              NamedTuple<FieldTypes...>>
struct Parser<wb_oracle::ForceNTReader, wb_oracle::ForceNTWriter,
              NamedTuple<FieldTypes...>, ProcessorsType> {
 private:
  using Impl = NamedTupleParser<
      wb_oracle::ForceNTReader, wb_oracle::ForceNTWriter,
      /*_ignore_empty_containers=*/false,
      /*_all_required=*/internal::no_optionals_v<ProcessorsType>,
      /*_no_field_names=*/internal::no_field_names_v<ProcessorsType>,
      ProcessorsType, FieldTypes...>;

 public:
  using InputVarType = typename wb_oracle::ForceNTReader::InputVarType;

  static Result<NamedTuple<FieldTypes...>> read(
      const wb_oracle::ForceNTReader& _r, const InputVarType& _var) noexcept {
    return Impl::read(_r, _var);
  }

  static auto read_view(const wb_oracle::ForceNTReader& _r,
                        const InputVarType& _var,
                        NamedTuple<FieldTypes...>* _view,
                        const bool _value_initialize_default_vals = false) {
    return Impl::read_view(_r, _var, _view, _value_initialize_default_vals);
  }

  static std::optional<Error> read_view_with_default(
      const wb_oracle::ForceNTReader& _r, const InputVarType& _var,
      NamedTuple<FieldTypes...>* _view) noexcept {
    return Impl::read_view_with_default(_r, _var, _view);
  }

  template <class P>
  static void write(const wb_oracle::ForceNTWriter& _w,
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

}  // namespace rfl::parsing

namespace wb_oracle {

// Verify our differential dispatch invariant at compile time!
struct DispatchProbeStruct {
  int a = 1;
  std::string b = "x";
};
static_assert(rfl::parsing::can_use_table_struct_parser_v<
              rfl::json::Reader, rfl::json::Writer, DispatchProbeStruct,
              rfl::Processors<>>);
static_assert(!rfl::parsing::can_use_table_struct_parser_v<
              ForceNTReader, ForceNTWriter, DispatchProbeStruct,
              rfl::Processors<>>);

// Generic JSON write / read / to_schema helpers parameterized by (R, W).
template <class R, class W, class T, class... Ps>
std::string rw_write(const T& _obj) {
  using ParentType = rfl::parsing::Parent<W>;
  auto w = W();
  rfl::parsing::Parser<R, W, std::remove_cvref_t<T>,
                       rfl::Processors<Ps...>>::write(w, _obj,
                                                      typename ParentType::Root{});
  yyjson_write_err err;
  const char* json_c_str = yyjson_mut_write_opts(w.doc(), 0, NULL, NULL, &err);
  if (!json_c_str) {
    throw std::runtime_error("yyjson write failed: " + std::string(err.msg));
  }
  std::string out(json_c_str);
  std::free(const_cast<char*>(json_c_str));
  return out;
}

template <class R, class W, class T, class... Ps>
rfl::Result<rfl::internal::wrap_in_rfl_array_t<T>> rw_read(
    const std::string_view _json_str) {
  yyjson_read_err err;
  yyjson_doc* doc = yyjson_read_opts(const_cast<char*>(_json_str.data()),
                                     _json_str.size(), 0, NULL, &err);
  if (!doc) {
    return rfl::error("Could not parse document: " + std::string(err.msg));
  }
  yyjson_val* root = yyjson_doc_get_root(doc);
  const auto r = R();
  auto res =
      rfl::parsing::Parser<R, W, T, rfl::Processors<Ps...>>::read(
          r, typename R::InputVarType(root));
  yyjson_doc_free(doc);
  return res;
}

template <class R, class W, class T, class... Ps>
std::string rw_to_schema() {
  using P = rfl::Processors<Ps...>;
  const auto internal_schema = rfl::parsing::schema::make<R, W, T, P>();
  return rfl::json::to_schema_internal_schema(
      internal_schema, 0, rfl::internal::default_if_missing_v<P>);
}

// ============================================================================
// Deterministic JSON input mutator (using yyjson for exact structural edits).
// ============================================================================

struct MutatedInput {
  std::string label;
  std::string json;
};

inline std::string yyjson_mut_to_string(yyjson_mut_doc* doc) {
  yyjson_write_err err;
  char* s = yyjson_mut_write_opts(doc, 0, NULL, NULL, &err);
  if (!s) {
    return "{}";
  }
  std::string out(s);
  std::free(s);
  return out;
}

inline std::vector<MutatedInput> generate_mutations(
    const std::string& canonical_json, const bool is_no_field_names) {
  std::vector<MutatedInput> out;
  out.push_back({"canonical", canonical_json});

  yyjson_read_err rerr;
  yyjson_doc* doc = yyjson_read_opts(const_cast<char*>(canonical_json.data()),
                                     canonical_json.size(), 0, NULL, &rerr);
  if (!doc) {
    return out;
  }
  yyjson_val* root = yyjson_doc_get_root(doc);

  if (yyjson_is_obj(root)) {
    // Collect (key, val) pairs
    std::vector<std::pair<yyjson_val*, yyjson_val*>> kvs;
    yyjson_obj_iter iter;
    yyjson_obj_iter_init(root, &iter);
    yyjson_val* k = nullptr;
    while ((k = yyjson_obj_iter_next(&iter))) {
      kvs.emplace_back(k, yyjson_obj_iter_get_val(k));
    }
    const std::size_t n = kvs.size();

    auto build_obj = [&](const std::vector<std::size_t>& order,
                         const std::optional<std::size_t>& dup_idx = std::nullopt,
                         const bool dup_wrong_type = false,
                         const bool add_extras = false,
                         const std::optional<std::size_t>& bad_type_idx = std::nullopt,
                         const std::optional<std::size_t>& null_idx = std::nullopt) {
      yyjson_mut_doc* mdoc = yyjson_mut_doc_new(NULL);
      yyjson_mut_val* mroot = yyjson_mut_obj(mdoc);
      yyjson_mut_doc_set_root(mdoc, mroot);
      for (const std::size_t idx : order) {
        yyjson_mut_val* mk = yyjson_val_mut_copy(mdoc, kvs[idx].first);
        yyjson_mut_val* mv = nullptr;
        if (bad_type_idx && *bad_type_idx == idx) {
          // Pick an incompatible JSON value type
          if (yyjson_is_obj(kvs[idx].second)) {
            mv = yyjson_mut_arr(mdoc);
            yyjson_mut_arr_add_int(mdoc, mv, 999);
          } else {
            mv = yyjson_mut_obj(mdoc);
            yyjson_mut_obj_add_bool(mdoc, mv, "__type_mismatch__", true);
          }
        } else if (null_idx && *null_idx == idx) {
          mv = yyjson_mut_null(mdoc);
        } else {
          mv = yyjson_val_mut_copy(mdoc, kvs[idx].second);
        }
        yyjson_mut_obj_add(mroot, mk, mv);
        if (dup_idx && *dup_idx == idx) {
          yyjson_mut_val* mk2 = yyjson_val_mut_copy(mdoc, kvs[idx].first);
          yyjson_mut_val* mv2 = dup_wrong_type
                                    ? yyjson_mut_str(mdoc, "__dup_wrong_type__")
                                    : yyjson_val_mut_copy(mdoc, kvs[idx].second);
          yyjson_mut_obj_add(mroot, mk2, mv2);
        }
      }
      if (add_extras) {
        yyjson_mut_obj_add_int(mdoc, mroot, "__oracle_extra_int__", 777);
        yyjson_mut_obj_add_str(mdoc, mroot, "__oracle_extra_str__", "extra_val");
      }
      std::string res = yyjson_mut_to_string(mdoc);
      yyjson_mut_doc_free(mdoc);
      return res;
    };

    if (n > 0) {
      // 1. Reverse key order (defeats sequential cursor hint)
      std::vector<std::size_t> rev(n);
      for (std::size_t i = 0; i < n; ++i) rev[i] = n - 1 - i;
      out.push_back({"reordered_reverse", build_obj(rev)});

      // 2. Deterministic permutation (interleaved evens/odds)
      std::vector<std::size_t> shuf;
      shuf.reserve(n);
      for (std::size_t i = 1; i < n; i += 2) shuf.push_back(i);
      for (std::size_t i = 0; i < n; i += 2) shuf.push_back(i);
      out.push_back({"reordered_interleaved", build_obj(shuf)});

      // 3. Duplicate first key (same value & wrong type)
      std::vector<std::size_t> id(n);
      for (std::size_t i = 0; i < n; ++i) id[i] = i;
      out.push_back({"duplicate_first_same", build_obj(id, 0, false)});
      out.push_back({"duplicate_first_wrong_type", build_obj(id, 0, true)});

      // 4. Duplicate last key
      if (n > 1) {
        out.push_back({"duplicate_last_same", build_obj(id, n - 1, false)});
      }

      // 5. Missing first key
      std::vector<std::size_t> no_first(id.begin() + 1, id.end());
      out.push_back({"missing_first", build_obj(no_first)});

      // 6. Missing middle key (if n >= 3)
      if (n >= 3) {
        std::vector<std::size_t> no_mid;
        for (std::size_t i = 0; i < n; ++i) {
          if (i != n / 2) no_mid.push_back(i);
        }
        out.push_back({"missing_middle", build_obj(no_mid)});
      }

      // 7. Missing last key (if n >= 2)
      if (n >= 2) {
        std::vector<std::size_t> no_last(id.begin(), id.end() - 1);
        out.push_back({"missing_last", build_obj(no_last)});
      }

      // 8. Extra unknown keys
      out.push_back({"extra_unknown_keys", build_obj(id, std::nullopt, false, true)});

      // 9. Type mismatch on first key & middle key (triggers partial destruction!)
      out.push_back({"type_mismatch_first",
                     build_obj(id, std::nullopt, false, false, 0)});
      if (n >= 2) {
        out.push_back({"type_mismatch_middle",
                       build_obj(id, std::nullopt, false, false, n / 2)});
      }

      // 10. Null on first key
      out.push_back({"null_first",
                     build_obj(id, std::nullopt, false, false, std::nullopt, 0)});
    }

    // 11. Empty object, wrong root type, truncated/corrupt JSON
    out.push_back({"empty_object", "{}"});
    out.push_back({"wrong_root_array", "[1,2,3]"});
    if (canonical_json.size() > 2) {
      out.push_back(
          {"truncated_corrupt", canonical_json.substr(0, canonical_json.size() / 2)});
    }
  } else if (yyjson_is_arr(root)) {
    const std::size_t n = yyjson_arr_size(root);
    auto build_arr = [&](std::size_t limit, bool add_extra,
                         std::optional<std::size_t> bad_idx = std::nullopt,
                         std::optional<std::size_t> null_idx = std::nullopt) {
      yyjson_mut_doc* mdoc = yyjson_mut_doc_new(NULL);
      yyjson_mut_val* marr = yyjson_mut_arr(mdoc);
      yyjson_mut_doc_set_root(mdoc, marr);
      for (std::size_t i = 0; i < limit && i < n; ++i) {
        yyjson_val* elem = yyjson_arr_get(root, i);
        yyjson_mut_val* mv = nullptr;
        if (bad_idx && *bad_idx == i) {
          mv = yyjson_mut_obj(mdoc);
          yyjson_mut_obj_add_bool(mdoc, mv, "__bad__", true);
        } else if (null_idx && *null_idx == i) {
          mv = yyjson_mut_null(mdoc);
        } else {
          mv = yyjson_val_mut_copy(mdoc, elem);
        }
        yyjson_mut_arr_append(marr, mv);
      }
      if (add_extra) {
        yyjson_mut_arr_add_int(mdoc, marr, 99999);
      }
      std::string res = yyjson_mut_to_string(mdoc);
      yyjson_mut_doc_free(mdoc);
      return res;
    };

    if (n > 0) {
      out.push_back({"array_missing_last", build_arr(n - 1, false)});
      out.push_back({"array_extra_elem", build_arr(n, true)});
      out.push_back({"array_type_mismatch_first", build_arr(n, false, 0)});
      if (n >= 2) {
        out.push_back({"array_type_mismatch_mid", build_arr(n, false, n / 2)});
      }
      out.push_back({"array_null_first", build_arr(n, false, std::nullopt, 0)});
    }
    out.push_back({"empty_array", "[]"});
    out.push_back({"wrong_root_object", R"({"wrong":1})"});
    if (canonical_json.size() > 2) {
      out.push_back(
          {"truncated_corrupt", canonical_json.substr(0, canonical_json.size() / 2)});
    }
  } else {
    (void)is_no_field_names;
  }

  yyjson_doc_free(doc);
  return out;
}

// ============================================================================
// Oracle stats and divergence log
// ============================================================================

struct DivergenceRecord {
  std::string shape;
  std::string processors;
  std::string phase;     // "write", "schema", "read_agree", "read_value", "lifetime"
  std::string mutation;
  std::string detail;
};

struct OracleStats {
  std::size_t shapes_tested = 0;
  std::size_t combos_tested = 0;
  std::size_t combos_table_active = 0;
  std::size_t combos_fallback = 0;
  std::size_t write_checks = 0;
  std::size_t schema_checks = 0;
  std::size_t read_checks = 0;
  std::size_t lifetime_checks = 0;
  std::size_t error_msg_diffs = 0;
  std::vector<DivergenceRecord> divergences;
  std::vector<std::string> error_msg_diff_samples;

  void record_divergence(std::string shape, std::string procs,
                         std::string phase, std::string mut,
                         std::string detail) {
    divergences.push_back({std::move(shape), std::move(procs), std::move(phase),
                           std::move(mut), std::move(detail)});
  }
};

template <class T, class... Ps>
void run_differential_case(OracleStats& stats, const std::string& shape_name,
                           const std::string& proc_name, const T& sample,
                           const bool is_no_field_names = false,
                           const bool check_schema = true) {
  using P = rfl::Processors<Ps...>;
  constexpr bool table_active =
      rfl::parsing::can_use_table_struct_parser_v<rfl::json::Reader,
                                                  rfl::json::Writer, T, P>;
  constexpr bool nt_active =
      rfl::parsing::can_use_table_struct_parser_v<ForceNTReader, ForceNTWriter,
                                                  T, P>;
  static_assert(!nt_active, "ForceNTReader must never dispatch to TableStructParser");

  ++stats.combos_tested;
  if (table_active) {
    ++stats.combos_table_active;
  } else {
    ++stats.combos_fallback;
  }

  // 1. Differential write(sample)
  const std::string w_table =
      rw_write<rfl::json::Reader, rfl::json::Writer, T, Ps...>(sample);
  const std::string w_nt =
      rw_write<ForceNTReader, ForceNTWriter, T, Ps...>(sample);
  ++stats.write_checks;
  if (w_table != w_nt) {
    stats.record_divergence(
        shape_name, proc_name, "write", "sample",
        "table=" + w_table.substr(0, 160) + " | nt=" + w_nt.substr(0, 160));
  }

  // 2. Differential to_schema<T>()
  if (check_schema) {
    const std::string s_table =
        rw_to_schema<rfl::json::Reader, rfl::json::Writer, T, Ps...>();
    const std::string s_nt =
        rw_to_schema<ForceNTReader, ForceNTWriter, T, Ps...>();
    ++stats.schema_checks;
    if (s_table != s_nt) {
      stats.record_divergence(
          shape_name, proc_name, "schema", "to_schema",
          "table_len=" + std::to_string(s_table.size()) +
              " nt_len=" + std::to_string(s_nt.size()) +
              " | table=" + s_table.substr(0, 160) +
              " | nt=" + s_nt.substr(0, 160));
    }
  }

  // 3. Differential read<T>(mutated_json) + strict Tracked lifetime invariants
  // Use w_nt as canonical baseline when write matched (or w_table if testing
  // table-produced JSON; test both if they diverged!).
  auto mutations = generate_mutations(w_nt, is_no_field_names);
  if (w_table != w_nt) {
    mutations.push_back({"table_canonical", w_table});
  }

  for (const auto& mut : mutations) {
    ++stats.read_checks;

    // Baseline live count BEFORE read (since `sample` itself may hold Tracked objects!)
    const int64_t base_live = LiveCounter::live.load();
    const int64_t base_dd = LiveCounter::double_destroys.load();

    bool table_ok = false;
    std::string table_out_or_err;
    {
      auto res_table =
          rw_read<rfl::json::Reader, rfl::json::Writer, T, Ps...>(mut.json);
      table_ok = res_table.has_value();
      if (table_ok) {
        table_out_or_err =
            rw_write<ForceNTReader, ForceNTWriter, T, Ps...>(*res_table);
      } else {
        table_out_or_err = res_table.error().what();
      }
    }
    ++stats.lifetime_checks;
    if (LiveCounter::live.load() != base_live ||
        LiveCounter::double_destroys.load() != base_dd) {
      stats.record_divergence(
          shape_name, proc_name, "lifetime_table", mut.label,
          "live_delta=" + std::to_string(LiveCounter::live.load() - base_live) +
              " double_destroys=" +
              std::to_string(LiveCounter::double_destroys.load() - base_dd));
    }

    bool nt_ok = false;
    std::string nt_out_or_err;
    {
      auto res_nt = rw_read<ForceNTReader, ForceNTWriter, T, Ps...>(mut.json);
      nt_ok = res_nt.has_value();
      if (nt_ok) {
        nt_out_or_err =
            rw_write<ForceNTReader, ForceNTWriter, T, Ps...>(*res_nt);
      } else {
        nt_out_or_err = res_nt.error().what();
      }
    }
    ++stats.lifetime_checks;
    if (LiveCounter::live.load() != base_live ||
        LiveCounter::double_destroys.load() != base_dd) {
      stats.record_divergence(
          shape_name, proc_name, "lifetime_nt", mut.label,
          "live_delta=" + std::to_string(LiveCounter::live.load() - base_live) +
              " double_destroys=" +
              std::to_string(LiveCounter::double_destroys.load() - base_dd));
    }

    if (table_ok != nt_ok) {
      stats.record_divergence(
          shape_name, proc_name, "read_agree", mut.label,
          "table_ok=" + std::string(table_ok ? "true" : "false") +
              " nt_ok=" + std::string(nt_ok ? "true" : "false") +
              " | table=" + table_out_or_err.substr(0, 140) +
              " | nt=" + nt_out_or_err.substr(0, 140));
    } else if (table_ok) {
      if (table_out_or_err != nt_out_or_err) {
        stats.record_divergence(
            shape_name, proc_name, "read_value", mut.label,
            "table=" + table_out_or_err.substr(0, 140) +
                " | nt=" + nt_out_or_err.substr(0, 140));
      }
    } else {
      if (table_out_or_err != nt_out_or_err) {
        ++stats.error_msg_diffs;
        if (stats.error_msg_diff_samples.size() < 20) {
          stats.error_msg_diff_samples.push_back(
              shape_name + " [" + proc_name + "] (" + mut.label +
              "): table_err=\"" + table_out_or_err + "\" vs nt_err=\"" +
              nt_out_or_err + "\"");
        }
      }
    }
  }
}

enum class MatrixTier {
  Minimal,     // 3 processors: <>, SnakeCaseToCamelCase, DefaultIfMissing (or NoExtraFields)
  WideLight,   // 4-5 high-signal processors (for wide/generated shapes)
  Core,        // 8 core processors (default + all 5 case transforms + DefaultIfMissing + NoExtraFields)
  Full,        // Full 22-processor & combination matrix
};

template <class T, bool HasExtra = false, bool DefaultConstructible = true,
          bool CheckSchema = true>
void test_shape_matrix(OracleStats& stats, const std::string& name,
                       const T& sample, const MatrixTier tier = MatrixTier::Full) {
  ++stats.shapes_tested;

  run_differential_case<T>(stats, name, "<>", sample, false, CheckSchema);
  if (tier == MatrixTier::Minimal) {
    run_differential_case<T, rfl::SnakeCaseToCamelCase>(
        stats, name, "SnakeCaseToCamelCase", sample, false, CheckSchema);
    if constexpr (DefaultConstructible) {
      run_differential_case<T, rfl::DefaultIfMissing>(
          stats, name, "DefaultIfMissing", sample, false, CheckSchema);
    } else if constexpr (!HasExtra) {
      run_differential_case<T, rfl::NoExtraFields>(
          stats, name, "NoExtraFields", sample, false, CheckSchema);
    }
    return;
  }

  run_differential_case<T, rfl::SnakeCaseToCamelCase>(
      stats, name, "SnakeCaseToCamelCase", sample, false, CheckSchema);
  if constexpr (!HasExtra) {
    run_differential_case<T, rfl::NoExtraFields>(stats, name, "NoExtraFields",
                                                 sample, false, CheckSchema);
  }
  if constexpr (DefaultConstructible) {
    run_differential_case<T, rfl::DefaultIfMissing>(
        stats, name, "DefaultIfMissing", sample, false, CheckSchema);
  }

  if (tier == MatrixTier::WideLight) {
    if constexpr (!HasExtra) {
      run_differential_case<T, rfl::NoFieldNames>(stats, name, "NoFieldNames",
                                                  sample, true, CheckSchema);
    } else {
      run_differential_case<T, rfl::CamelCaseToSnakeCase>(
          stats, name, "CamelCaseToSnakeCase", sample, false, CheckSchema);
    }
    return;
  }

  run_differential_case<T, rfl::SnakeCaseToPascalCase>(
      stats, name, "SnakeCaseToPascalCase", sample, false, CheckSchema);
  run_differential_case<T, rfl::CamelCaseToSnakeCase>(
      stats, name, "CamelCaseToSnakeCase", sample, false, CheckSchema);
  run_differential_case<T, rfl::SnakeCaseToKebabCase>(
      stats, name, "SnakeCaseToKebabCase", sample, false, CheckSchema);
  run_differential_case<T, rfl::ToAllCaps>(stats, name, "ToAllCaps", sample,
                                           false, CheckSchema);

  if (tier == MatrixTier::Core) {
    return;
  }

  // Extended processors & combinations
  run_differential_case<T, rfl::FailFast>(stats, name, "FailFast", sample,
                                          false, CheckSchema);
  run_differential_case<T, rfl::NoOptionals>(stats, name, "NoOptionals", sample,
                                             false, CheckSchema);
  run_differential_case<T, rfl::UnderlyingEnums>(
      stats, name, "UnderlyingEnums", sample, false, CheckSchema);
  run_differential_case<T, rfl::EnumNamesOnly>(stats, name, "EnumNamesOnly",
                                               sample, false, CheckSchema);
  if constexpr (!HasExtra) {
    run_differential_case<T, rfl::AddTagsToVariants>(
        stats, name, "AddTagsToVariants", sample, false, CheckSchema);
  }
  run_differential_case<T, rfl::AddStructName<"kind">>(
      stats, name, "AddStructName", sample, false, CheckSchema);

  if constexpr (DefaultConstructible) {
    run_differential_case<T, rfl::SnakeCaseToCamelCase, rfl::DefaultIfMissing>(
        stats, name, "SnakeCaseToCamelCase+DefaultIfMissing", sample, false,
        CheckSchema);
  }
  if constexpr (!HasExtra) {
    run_differential_case<T, rfl::SnakeCaseToCamelCase, rfl::NoExtraFields>(
        stats, name, "SnakeCaseToCamelCase+NoExtraFields", sample, false,
        CheckSchema);
    if constexpr (DefaultConstructible) {
      run_differential_case<T, rfl::SnakeCaseToPascalCase,
                            rfl::DefaultIfMissing, rfl::NoExtraFields>(
          stats, name, "SnakeCaseToPascalCase+DefaultIfMissing+NoExtraFields",
          sample, false, CheckSchema);
    }
    run_differential_case<T, rfl::NoFieldNames>(stats, name, "NoFieldNames",
                                                sample, true, CheckSchema);
    if constexpr (DefaultConstructible) {
      run_differential_case<T, rfl::NoFieldNames, rfl::DefaultIfMissing>(
          stats, name, "NoFieldNames+DefaultIfMissing", sample, true,
          CheckSchema);
    }
    run_differential_case<T, rfl::NoFieldNames, rfl::NoOptionals>(
        stats, name, "NoFieldNames+NoOptionals", sample, true, CheckSchema);
    run_differential_case<T, rfl::SnakeCaseToKebabCase, rfl::FailFast,
                          rfl::NoExtraFields>(
        stats, name, "SnakeCaseToKebabCase+FailFast+NoExtraFields", sample,
        false, CheckSchema);
    run_differential_case<T, rfl::UnderlyingEnums, rfl::AddTagsToVariants,
                          rfl::NoExtraFields>(
        stats, name, "UnderlyingEnums+AddTagsToVariants+NoExtraFields", sample,
        false, CheckSchema);
  }
  run_differential_case<T, rfl::CamelCaseToSnakeCase, rfl::ToAllCaps>(
      stats, name, "CamelCaseToSnakeCase+ToAllCaps", sample, false,
      CheckSchema);
  run_differential_case<T, rfl::AddStructName<"kind">,
                        rfl::SnakeCaseToCamelCase>(
      stats, name, "AddStructName+SnakeCaseToCamelCase", sample, false,
      CheckSchema);
}

void run_handcrafted_b(OracleStats& stats);
void run_generated_small_a(OracleStats& stats);
void run_generated_small_b(OracleStats& stats);
void run_generated_w24(OracleStats& stats);
void run_generated_w32_a(OracleStats& stats);
void run_generated_w32_b(OracleStats& stats);
void run_generated_w48(OracleStats& stats);
void run_generated_w64_plain(OracleStats& stats);
void run_generated_w64_rich(OracleStats& stats);
void run_generated_w64_flatten(OracleStats& stats);
void run_generated_w64_extra(OracleStats& stats);
void run_generated_w64_moveonly(OracleStats& stats);
void run_generated_seeded(OracleStats& stats);

}  // namespace wb_oracle

#endif  // WORKBENCH_ORACLE_HARNESS_HPP_
