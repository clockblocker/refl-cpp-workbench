// Compile as-is for a flat 240-field DTO, or with -DMODE_FLATTEN for 12 sections.
#include <string>
#include <rfl/Flatten.hpp>
#include <rfl/Omittable.hpp>
#include <rfl/Validator.hpp>
#include <rfl/comparisons.hpp>
#include <rfl/json.hpp>

using Port = rfl::Validator<int, rfl::Minimum<0>, rfl::Maximum<65535>>;
enum class Layout { Original, Subfolder, NoSubfolder };

#define DECL_20_FIELDS(P) \
  int P##_i0 = 0; int P##_i1 = 1; int P##_i2 = 2; int P##_i3 = 3; int P##_i4 = 4; \
  bool P##_b0 = false; bool P##_b1 = true; bool P##_b2 = false; bool P##_b3 = true; bool P##_b4 = false; \
  std::string P##_s0; std::string P##_s1; std::string P##_s2; std::string P##_s3; std::string P##_s4; \
  Port P##_p0 = 80; Port P##_p1 = 443; Layout P##_e0 = Layout::Original; double P##_d0 = 1.0; int P##_i5 = 5;

#define DECL_20_PATCH(P) \
  rfl::Omittable<int> P##_i0; rfl::Omittable<int> P##_i1; rfl::Omittable<int> P##_i2; rfl::Omittable<int> P##_i3; rfl::Omittable<int> P##_i4; \
  rfl::Omittable<bool> P##_b0; rfl::Omittable<bool> P##_b1; rfl::Omittable<bool> P##_b2; rfl::Omittable<bool> P##_b3; rfl::Omittable<bool> P##_b4; \
  rfl::Omittable<std::string> P##_s0; rfl::Omittable<std::string> P##_s1; rfl::Omittable<std::string> P##_s2; rfl::Omittable<std::string> P##_s3; rfl::Omittable<std::string> P##_s4; \
  rfl::Omittable<Port> P##_p0; rfl::Omittable<Port> P##_p1; rfl::Omittable<Layout> P##_e0; rfl::Omittable<double> P##_d0; rfl::Omittable<int> P##_i5;

#ifdef MODE_FLATTEN
struct S0 { DECL_20_FIELDS(s0) }; struct S1 { DECL_20_FIELDS(s1) }; struct S2 { DECL_20_FIELDS(s2) };
struct S3 { DECL_20_FIELDS(s3) }; struct S4 { DECL_20_FIELDS(s4) }; struct S5 { DECL_20_FIELDS(s5) };
struct S6 { DECL_20_FIELDS(s6) }; struct S7 { DECL_20_FIELDS(s7) }; struct S8 { DECL_20_FIELDS(s8) };
struct S9 { DECL_20_FIELDS(s9) }; struct S10 { DECL_20_FIELDS(s10) }; struct S11 { DECL_20_FIELDS(s11) };

struct WideResponse {
  rfl::Flatten<S0> f0; rfl::Flatten<S1> f1; rfl::Flatten<S2> f2; rfl::Flatten<S3> f3;
  rfl::Flatten<S4> f4; rfl::Flatten<S5> f5; rfl::Flatten<S6> f6; rfl::Flatten<S7> f7;
  rfl::Flatten<S8> f8; rfl::Flatten<S9> f9; rfl::Flatten<S10> f10; rfl::Flatten<S11> f11;
};

struct P0 { DECL_20_PATCH(s0) }; struct P1 { DECL_20_PATCH(s1) }; struct P2 { DECL_20_PATCH(s2) };
struct P3 { DECL_20_PATCH(s3) }; struct P4 { DECL_20_PATCH(s4) }; struct P5 { DECL_20_PATCH(s5) };
struct P6 { DECL_20_PATCH(s6) }; struct P7 { DECL_20_PATCH(s7) }; struct P8 { DECL_20_PATCH(s8) };
struct P9 { DECL_20_PATCH(s9) }; struct P10 { DECL_20_PATCH(s10) }; struct P11 { DECL_20_PATCH(s11) };

struct WidePatch {
  rfl::Flatten<P0> f0; rfl::Flatten<P1> f1; rfl::Flatten<P2> f2; rfl::Flatten<P3> f3;
  rfl::Flatten<P4> f4; rfl::Flatten<P5> f5; rfl::Flatten<P6> f6; rfl::Flatten<P7> f7;
  rfl::Flatten<P8> f8; rfl::Flatten<P9> f9; rfl::Flatten<P10> f10; rfl::Flatten<P11> f11;
};
#else
struct WideResponse {
  DECL_20_FIELDS(s0) DECL_20_FIELDS(s1) DECL_20_FIELDS(s2) DECL_20_FIELDS(s3)
  DECL_20_FIELDS(s4) DECL_20_FIELDS(s5) DECL_20_FIELDS(s6) DECL_20_FIELDS(s7)
  DECL_20_FIELDS(s8) DECL_20_FIELDS(s9) DECL_20_FIELDS(s10) DECL_20_FIELDS(s11)
};
struct WidePatch {
  DECL_20_PATCH(s0) DECL_20_PATCH(s1) DECL_20_PATCH(s2) DECL_20_PATCH(s3)
  DECL_20_PATCH(s4) DECL_20_PATCH(s5) DECL_20_PATCH(s6) DECL_20_PATCH(s7)
  DECL_20_PATCH(s8) DECL_20_PATCH(s9) DECL_20_PATCH(s10) DECL_20_PATCH(s11)
};
#endif

std::string roundtrip(const WideResponse& r, const std::string& patch_json) {
  auto parsed = rfl::json::read<WidePatch>(patch_json);
  return parsed ? rfl::json::write(r) : parsed.error().what();
}
