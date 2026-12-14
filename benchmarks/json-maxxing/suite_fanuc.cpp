#include "suite_internal.hpp"

#include "rmi/packets.hpp"
#include "rmi/struct.hpp"

#include <rfl.hpp>
#include <rfl/json.hpp>

#include <array>
#include <cstdint>
#include <stdexcept>
#include <string>
#include <utility>

namespace json_maxxing {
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

void init_fanuc(const SuitePaths&) {
  g_fanuc.batch = make_fanuc_batch();
  g_fanuc.f_lin = rfl::json::write(g_fanuc.batch.linear_req);
  g_fanuc.f_st = rfl::json::write(g_fanuc.batch.status_resp);
  g_fanuc.f_ja = rfl::json::write(g_fanuc.batch.joints_resp);
  g_fanuc.f_ext = rfl::json::write(g_fanuc.batch.ext_status_resp);
  g_fanuc.f_err = rfl::json::write(g_fanuc.batch.error_resp);

  auto a = rfl::json::read<rmi::LinearMotionPacket::Request>(g_fanuc.f_lin);
  auto b = rfl::json::read<rmi::StatusRequestPacket::Response>(g_fanuc.f_st);
  auto c = rfl::json::read<rmi::ReadJointAnglesPacket::Response>(g_fanuc.f_ja);
  auto d = rfl::json::read<rmi::GetExtendedStatusPacket::Response>(g_fanuc.f_ext);
  auto e = rfl::json::read<rmi::ReadErrorPacket::Response>(g_fanuc.f_err);
  if (!a || !b || !c || !d || !e) {
    throw std::runtime_error("fanuc RMI JSON round-trip failed");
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
               auto r1 = rfl::json::read<rmi::LinearMotionPacket::Request>(g_fanuc.f_lin);
               auto r2 = rfl::json::read<rmi::StatusRequestPacket::Response>(g_fanuc.f_st);
               auto r3 = rfl::json::read<rmi::ReadJointAnglesPacket::Response>(g_fanuc.f_ja);
               auto r4 = rfl::json::read<rmi::GetExtendedStatusPacket::Response>(g_fanuc.f_ext);
               auto r5 = rfl::json::read<rmi::ReadErrorPacket::Response>(g_fanuc.f_err);
               sink += static_cast<uint64_t>(r1->SequenceID + r2->NextSequenceID + r3->TimeTag +
                                             r4->GenOverride + r5->Count.value_or(0));
             }
             return sink;
           });
  add_case("fanuc_rmi_write", "consumer", "fanuc", "write", fanuc_bytes, fanuc_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += RFL_BENCH_WRITE_LEN(g_fanuc.batch.linear_req, buf) +
                       RFL_BENCH_WRITE_LEN(g_fanuc.batch.status_resp, buf) +
                       RFL_BENCH_WRITE_LEN(g_fanuc.batch.joints_resp, buf) +
                       RFL_BENCH_WRITE_LEN(g_fanuc.batch.ext_status_resp, buf) +
                       RFL_BENCH_WRITE_LEN(g_fanuc.batch.error_resp, buf);
             }
             return sink;
           });

  // Failed-probe path from RMIConnection::checkForPacketInJSONResponses (rmi/src/rmi.cpp:290-344):
  // Every buffered non-instruction response is probed with IsInstruction() (InstructionResponse),
  // push packet types (CommunicationPacket, SystemFaultPacket), and mismatched response structs.
  const std::array<const std::string*, 4> non_instr_resps = {
      &g_fanuc.f_st, &g_fanuc.f_ja, &g_fanuc.f_ext, &g_fanuc.f_err};
  uint64_t verify_misses = 0;
  uint64_t verify_mask = 0;
  std::size_t probe_bytes = 0;
  int bit = 0;
  for (const std::string* msg : non_instr_resps) {
    const auto p1 = rfl::json::read<rmi::InstructionResponse>(*msg);
    const auto p2 = rfl::json::read<rmi::LinearMotionPacket::Response>(*msg);
    const auto p3 = rfl::json::read<rmi::CommunicationPacket>(*msg);
    const auto p4 = rfl::json::read<rmi::SystemFaultPacket>(*msg);
    const auto p5 = rfl::json::read<rmi::GetCartesianPositionPacket::Response>(*msg);
    const bool rejected[5] = {!p1, !p2, !p3, !p4, !p5};
    for (bool r : rejected) {
      if (!r) {
        throw std::runtime_error("fanuc_rmi_probe_miss: mismatched probe unexpectedly succeeded");
      }
      ++verify_misses;
      verify_mask |= (uint64_t{1} << bit++);
      probe_bytes += msg->size();
    }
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
                 auto p1 = rfl::json::read<rmi::InstructionResponse>(*msg);
                 auto p2 = rfl::json::read<rmi::LinearMotionPacket::Response>(*msg);
                 auto p3 = rfl::json::read<rmi::CommunicationPacket>(*msg);
                 auto p4 = rfl::json::read<rmi::SystemFaultPacket>(*msg);
                 auto p5 = rfl::json::read<rmi::GetCartesianPositionPacket::Response>(*msg);
                 misses += static_cast<uint64_t>(!p1) + static_cast<uint64_t>(!p2) +
                           static_cast<uint64_t>(!p3) + static_cast<uint64_t>(!p4) +
                           static_cast<uint64_t>(!p5);
               }
               sink += misses;
             }
             return sink;
           });
}

}  // namespace json_maxxing
