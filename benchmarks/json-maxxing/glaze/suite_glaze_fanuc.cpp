#include "glaze_common.hpp"

#include "rmi/packets.hpp"
#include "rmi/struct.hpp"

#include <array>
#include <cmath>
#include <cstdint>
#include <stdexcept>
#include <string>
#include <utility>

namespace json_maxxing::glaze_bench {
namespace {

struct FanucRmiBatch {
  rmi::LinearMotionPacket::Request linear_req;
  rmi::StatusRequestPacket::Response status_resp;
  rmi::ReadJointAnglesPacket::Response joints_resp;
  rmi::GetExtendedStatusPacket::Response ext_status_resp;
  rmi::ReadErrorPacket::Response error_resp;
};

FanucRmiBatch make_fanuc_batch() {
  rmi::LinearMotionPacket::Request lin{};
  lin.SequenceID = 42;
  lin.Configuration = rmi::ConfigurationData{
      .UToolNumber = 1, .UFrameNumber = 2, .Front = 1, .Up = 1, .Left = 0,
      .Flip = 0, .Turn4 = 0, .Turn5 = 0, .Turn6 = 0};
  lin.Position = rmi::PositionData{
      .X = 520.25f, .Y = -125.5f, .Z = 410.75f, .W = 180.0f, .P = 0.0f,
      .R = -90.0f, .Ext1 = 0.0f, .Ext2 = 0.0f, .Ext3 = 0.0f};
  lin.SpeedType = "mmSec";
  lin.Speed = 250;
  lin.TermType = "CNT";
  lin.TermValue = 50;
  lin.ACC = 80;
  lin.OffsetPRNumber = 10;

  rmi::StatusRequestPacket::Response st{};
  st.ErrorID = 0; st.ServoReady = 1; st.TPMode = 0; st.RMIMotionStatus = 1;
  st.ProgramStatus = 1; st.SingleStepMode = 0; st.NumberUTool = 1;
  st.NextSequenceID = 43; st.NumberUFrame = 2; st.Override = 100;

  rmi::ReadJointAnglesPacket::Response ja{};
  ja.ErrorID = 0; ja.TimeTag = 123456;
  ja.JointAngle = rmi::JointAngleData{
      .J1 = 10.5f, .J2 = -20.25f, .J3 = 35.0f, .J4 = 0.0f, .J5 = -45.5f, .J6 = 90.0f};
  ja.Group = 1;

  rmi::GetExtendedStatusPacket::Response ext{};
  ext.ErrorID = 0; ext.ErrorCode = "NONE"; ext.InMotion = 1;
  ext.ControlMode = "AUTO"; ext.DrivesPowered = 1; ext.GenOverride = 100;
  ext.SpeedClampLimit = 250.0f;

  rmi::ReadErrorPacket::Response err{};
  err.ErrorID = 0; err.Count = 2; err.ErrorData = "SYST-000 OK";
  err.ErrorData2 = "MOTN-000 READY";

  return FanucRmiBatch{std::move(lin), std::move(st), std::move(ja),
                       std::move(ext), std::move(err)};
}

struct FanucFixtures {
  FanucRmiBatch batch;
  std::string f_lin, f_st, f_ja, f_ext, f_err;
};

FanucFixtures g_fanuc;

}  // namespace

void init_glaze_fanuc(const SuitePaths&) {
  g_fanuc.batch = make_fanuc_batch();
  g_fanuc.f_lin = write_checked<kWriteOpts>(g_fanuc.batch.linear_req, "fanuc_lin");
  g_fanuc.f_st = write_checked<kWriteOpts>(g_fanuc.batch.status_resp, "fanuc_st");
  g_fanuc.f_ja = write_checked<kWriteOpts>(g_fanuc.batch.joints_resp, "fanuc_ja");
  g_fanuc.f_ext = write_checked<kWriteOpts>(g_fanuc.batch.ext_status_resp, "fanuc_ext");
  g_fanuc.f_err = write_checked<kWriteOpts>(g_fanuc.batch.error_resp, "fanuc_err");

  // Verify nullopt omission & numeric uint8_t wire representation
  if (g_fanuc.f_lin.find("null") != std::string::npos ||
      g_fanuc.f_st.find("\"Override\":100") == std::string::npos) {
    throw std::runtime_error("fanuc wire format verification failed");
  }

  auto a = read_checked<kReadOpts, rmi::LinearMotionPacket::Request>(g_fanuc.f_lin, "fanuc_lin_rt");
  auto b = read_checked<kReadOpts, rmi::StatusRequestPacket::Response>(g_fanuc.f_st, "fanuc_st_rt");
  auto c = read_checked<kReadOpts, rmi::ReadJointAnglesPacket::Response>(g_fanuc.f_ja, "fanuc_ja_rt");
  auto d = read_checked<kReadOpts, rmi::GetExtendedStatusPacket::Response>(g_fanuc.f_ext, "fanuc_ext_rt");
  auto e = read_checked<kReadOpts, rmi::ReadErrorPacket::Response>(g_fanuc.f_err, "fanuc_err_rt");

  if (a.SequenceID != 42 || a.Speed != 250 || a.TermValue != 50 ||
      a.ACC != std::optional<uint8_t>(80) || a.OffsetPRNumber != std::optional<uint16_t>(10) ||
      a.WristJoint.has_value() || std::abs(a.Position.X - 520.25f) > 1e-4f ||
      b.NextSequenceID != 43 || b.Override != 100 || b.ServoReady != 1 ||
      c.TimeTag != 123456 || c.Group != std::optional<uint8_t>(1) ||
      std::abs(c.JointAngle.J5 - (-45.5f)) > 1e-4f ||
      d.GenOverride != 100 || d.ErrorCode != std::optional<std::string>("NONE") ||
      e.Count != std::optional<uint8_t>(2) || e.ErrorData != "SYST-000 OK" ||
      e.ErrorData2 != std::optional<std::string>("MOTN-000 READY") || e.ErrorData3.has_value()) {
    throw std::runtime_error("fanuc RMI JSON round-trip field mismatch");
  }

  const std::string fanuc_hash = fnv1a_64_hex(
      g_fanuc.f_lin + "\n" + g_fanuc.f_st + "\n" + g_fanuc.f_ja + "\n" +
      g_fanuc.f_ext + "\n" + g_fanuc.f_err);
  const double fanuc_bytes = static_cast<double>(
      g_fanuc.f_lin.size() + g_fanuc.f_st.size() + g_fanuc.f_ja.size() +
      g_fanuc.f_ext.size() + g_fanuc.f_err.size());

  add_case("fanuc_rmi_read", "consumer", "fanuc", "read", fanuc_bytes, fanuc_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               rmi::LinearMotionPacket::Request r1{};
               rmi::StatusRequestPacket::Response r2{};
               rmi::ReadJointAnglesPacket::Response r3{};
               rmi::GetExtendedStatusPacket::Response r4{};
               rmi::ReadErrorPacket::Response r5{};
               auto e1 = glz::read<kReadOpts>(r1, g_fanuc.f_lin);
               auto e2 = glz::read<kReadOpts>(r2, g_fanuc.f_st);
               auto e3 = glz::read<kReadOpts>(r3, g_fanuc.f_ja);
               auto e4 = glz::read<kReadOpts>(r4, g_fanuc.f_ext);
               auto e5 = glz::read<kReadOpts>(r5, g_fanuc.f_err);
               if (!e1 && !e2 && !e3 && !e4 && !e5) {
                 sink += static_cast<uint64_t>(r1.SequenceID + r2.NextSequenceID + r3.TimeTag +
                                               r4.GenOverride + r5.Count.value_or(0));
               }
             }
             return sink;
           });
  add_case("fanuc_rmi_write", "consumer", "fanuc", "write", fanuc_bytes, fanuc_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += bench_glz_write_len(g_fanuc.batch.linear_req, buf) +
                       bench_glz_write_len(g_fanuc.batch.status_resp, buf) +
                       bench_glz_write_len(g_fanuc.batch.joints_resp, buf) +
                       bench_glz_write_len(g_fanuc.batch.ext_status_resp, buf) +
                       bench_glz_write_len(g_fanuc.batch.error_resp, buf);
             }
             return sink;
           });

  // Failed-probe path: always enforce error_on_missing_keys = true (kReadStrictOpts)
  // so mismatched packet structs with missing required fields fail to parse.
  {
    // Verify missing-key rejection even when no unknown keys are present
    rmi::InstructionResponse subset_probe{};
    const std::string subset_json = R"({"ErrorID":0})";
    auto subset_ec = glz::read<kReadStrictOpts>(subset_probe, subset_json);
    if (subset_ec.ec != glz::error_code::missing_key) {
      throw std::runtime_error("fanuc_rmi_probe_miss: missing_key validation is not enforced");
    }
  }

  const std::array<const std::string*, 4> non_instr_resps = {
      &g_fanuc.f_st, &g_fanuc.f_ja, &g_fanuc.f_ext, &g_fanuc.f_err};
  uint64_t verify_misses = 0;
  uint64_t verify_mask = 0;
  std::size_t probe_bytes = 0;
  int bit = 0;
  for (const std::string* msg : non_instr_resps) {
    rmi::InstructionResponse p1{};
    rmi::LinearMotionPacket::Response p2{};
    rmi::CommunicationPacket p3{};
    rmi::SystemFaultPacket p4{};
    rmi::GetCartesianPositionPacket::Response p5{};
    const bool rejected[5] = {
        static_cast<bool>(glz::read<kReadStrictOpts>(p1, *msg)),
        static_cast<bool>(glz::read<kReadStrictOpts>(p2, *msg)),
        static_cast<bool>(glz::read<kReadStrictOpts>(p3, *msg)),
        static_cast<bool>(glz::read<kReadStrictOpts>(p4, *msg)),
        static_cast<bool>(glz::read<kReadStrictOpts>(p5, *msg)),
    };
    for (bool r : rejected) {
      if (!r) {
        throw std::runtime_error("fanuc_rmi_probe_miss: mismatched probe unexpectedly succeeded");
      }
      ++verify_misses;
      verify_mask |= (uint64_t{1} << bit++);
      probe_bytes += msg->size();
    }
  }
  if (verify_misses != 20) {
    throw std::runtime_error("fanuc_rmi_probe_miss: expected 20 misses");
  }
  const std::string probe_hash = fnv1a_64_hex(
      "misses=" + std::to_string(verify_misses) + ";mask=" + std::to_string(verify_mask) +
      ";bytes=" + std::to_string(probe_bytes) + ";wire=" + fanuc_hash);

  add_case("fanuc_rmi_probe_miss", "consumer", "fanuc", "read",
           static_cast<double>(probe_bytes), probe_hash,
           [](int iters) -> uint64_t {
             const std::array<const std::string*, 4> msgs = {
                 &g_fanuc.f_st, &g_fanuc.f_ja, &g_fanuc.f_ext, &g_fanuc.f_err};
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               uint64_t misses = 0;
               for (const std::string* msg : msgs) {
                 rmi::InstructionResponse p1{};
                 rmi::LinearMotionPacket::Response p2{};
                 rmi::CommunicationPacket p3{};
                 rmi::SystemFaultPacket p4{};
                 rmi::GetCartesianPositionPacket::Response p5{};
                 misses += static_cast<uint64_t>(static_cast<bool>(glz::read<kReadStrictOpts>(p1, *msg))) +
                           static_cast<uint64_t>(static_cast<bool>(glz::read<kReadStrictOpts>(p2, *msg))) +
                           static_cast<uint64_t>(static_cast<bool>(glz::read<kReadStrictOpts>(p3, *msg))) +
                           static_cast<uint64_t>(static_cast<bool>(glz::read<kReadStrictOpts>(p4, *msg))) +
                           static_cast<uint64_t>(static_cast<bool>(glz::read<kReadStrictOpts>(p5, *msg)));
               }
               sink += misses;
             }
             return sink;
           });
}

}  // namespace json_maxxing::glaze_bench
