#include "bench_common.hpp"

#include "gpio_config/gpio_config.hpp"
#include "rmi/packets.hpp"

#include <rfl/json.hpp>
#ifdef WB_FANUC_HAS_YAML
#include <rfl/yaml.hpp>
#endif

#include <stdexcept>
#include <string>
#include <vector>

namespace wb_consumer {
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
        .UToolNumber = 1,
        .UFrameNumber = 2,
        .Front = 1,
        .Up = 1,
        .Left = 0,
        .Flip = 0,
        .Turn4 = 0,
        .Turn5 = 0,
        .Turn6 = 0,
    };
    lin.Position = rmi::PositionData{
        .X = 520.25f,
        .Y = -125.5f,
        .Z = 410.75f,
        .W = 180.0f,
        .P = 0.0f,
        .R = -90.0f,
        .Ext1 = 0.0f,
        .Ext2 = 0.0f,
        .Ext3 = 0.0f,
    };
    lin.SpeedType = "mmSec";
    lin.Speed = 250;
    lin.TermType = "CNT";
    lin.TermValue = 50;
    lin.ACC = 80;
    lin.OffsetPRNumber = 10;

    rmi::StatusRequestPacket::Response st{};
    st.ErrorID = 0;
    st.ServoReady = 1;
    st.TPMode = 0;
    st.RMIMotionStatus = 1;
    st.ProgramStatus = 1;
    st.SingleStepMode = 0;
    st.NumberUTool = 1;
    st.NextSequenceID = 43;
    st.NumberUFrame = 2;
    st.Override = 100;

    rmi::ReadJointAnglesPacket::Response ja{};
    ja.ErrorID = 0;
    ja.TimeTag = 123456;
    ja.JointAngle = rmi::JointAngleData{
        .J1 = 10.5f, .J2 = -20.25f, .J3 = 35.0f, .J4 = 0.0f, .J5 = -45.5f, .J6 = 90.0f};
    ja.Group = 1;

    rmi::GetExtendedStatusPacket::Response ext{};
    ext.ErrorID = 0;
    ext.ErrorCode = "NONE";
    ext.InMotion = 1;
    ext.ControlMode = "AUTO";
    ext.DrivesPowered = 1;
    ext.GenOverride = 100;
    ext.SpeedClampLimit = 250.0f;

    rmi::ReadErrorPacket::Response err{};
    err.ErrorID = 0;
    err.Count = 2;
    err.ErrorData = "SYST-000 OK";
    err.ErrorData2 = "MOTN-000 READY";

    return FanucRmiBatch{
        .linear_req = std::move(lin),
        .status_resp = std::move(st),
        .joints_resp = std::move(ja),
        .ext_status_resp = std::move(ext),
        .error_resp = std::move(err),
    };
}

}  // namespace

void run_fanuc(bool do_bench, BenchOutput& out) {
    const auto batch = make_fanuc_batch();
    const std::string lin_json = rfl::json::write(batch.linear_req);
    const std::string st_json = rfl::json::write(batch.status_resp);
    const std::string ja_json = rfl::json::write(batch.joints_resp);
    const std::string ext_json = rfl::json::write(batch.ext_status_resp);
    const std::string err_json = rfl::json::write(batch.error_resp);

    const auto r_lin = rfl::json::read<rmi::LinearMotionPacket::Request>(lin_json);
    const auto r_st = rfl::json::read<rmi::StatusRequestPacket::Response>(st_json);
    const auto r_ja = rfl::json::read<rmi::ReadJointAnglesPacket::Response>(ja_json);
    const auto r_ext = rfl::json::read<rmi::GetExtendedStatusPacket::Response>(ext_json);
    const auto r_err = rfl::json::read<rmi::ReadErrorPacket::Response>(err_json);
    if (!r_lin || !r_st || !r_ja || !r_ext || !r_err) {
        throw std::runtime_error("fanuc RMI JSON round-trip failed");
    }
    out.golden.emplace_back(
        "fanuc_rmi_json_fnv1a",
        fnv1a_64_hex(lin_json + "\n" + st_json + "\n" + ja_json + "\n" + ext_json + "\n" +
                     err_json));

#ifdef WB_FANUC_HAS_YAML
    const std::string gpio_yaml = read_file_all(WB_FANUC_GPIO_YAML);
    const auto gpio_parsed = rfl::yaml::read<gpio_config::GPIOConfig>(gpio_yaml);
    if (!gpio_parsed || !gpio_parsed->gpio_topic_config.io_state.has_value()) {
        throw std::runtime_error("fanuc example_gpio_config.yaml read failed");
    }
    out.golden.emplace_back("fanuc_gpio_yaml_fnv1a",
                            fnv1a_64_hex(rfl::json::write(*gpio_parsed)));
#endif

    if (!do_bench) {
        return;
    }

    const double rmi_read_us = measure_us([&]() -> std::size_t {
        const auto a = rfl::json::read<rmi::LinearMotionPacket::Request>(lin_json);
        const auto b = rfl::json::read<rmi::StatusRequestPacket::Response>(st_json);
        const auto c = rfl::json::read<rmi::ReadJointAnglesPacket::Response>(ja_json);
        const auto d = rfl::json::read<rmi::GetExtendedStatusPacket::Response>(ext_json);
        const auto e = rfl::json::read<rmi::ReadErrorPacket::Response>(err_json);
        if (!a || !b || !c || !d || !e) {
            throw std::runtime_error("fanuc RMI read bench failed");
        }
        return static_cast<std::size_t>(a->SequenceID + b->NextSequenceID + c->TimeTag);
    });

    const double rmi_write_us = measure_us([&]() -> std::size_t {
        return rfl::json::write(batch.linear_req).size() +
               rfl::json::write(batch.status_resp).size() +
               rfl::json::write(batch.joints_resp).size() +
               rfl::json::write(batch.ext_status_resp).size() +
               rfl::json::write(batch.error_resp).size();
    });

    out.metrics.emplace_back("fanuc_rmi_json_read_us", rmi_read_us);
    out.metrics.emplace_back("fanuc_rmi_json_write_us", rmi_write_us);

#ifdef WB_FANUC_HAS_YAML
    const double gpio_yaml_us = measure_us([&]() -> std::size_t {
        const auto g = rfl::yaml::read<gpio_config::GPIOConfig>(gpio_yaml);
        if (!g) {
            throw std::runtime_error("fanuc GPIO YAML read bench failed");
        }
        return g->gpio_topic_config.io_state->size();
    });
    out.metrics.emplace_back("fanuc_gpio_yaml_read_us", gpio_yaml_us);
#endif
}

}  // namespace wb_consumer
