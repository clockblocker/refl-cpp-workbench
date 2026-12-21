// Feed identical wire bytes to real OBS protocol handlers without sockets.
// One process per sample. Only the decode, dispatch and encode loop is timed.
#include <chrono>
#include <cstdlib>
#include <iostream>
#include <memory>
#include <string>
#include <stdexcept>
#include <utility>
#include <vector>
#include <variant>

#include "Config.h"
#include "mock_obs_state.h"
#include "websocketserver/WebSocketServer.h"
#ifdef OBS_JSON_BRIDGE
#include "protocol/MsgPack.h"
#endif

namespace {
using Bytes = std::vector<std::uint8_t>;

auto call(WebSocketServer& server, const SessionPtr& session,
          const std::string& bytes, bool binary) {
  WebSocketServer::ProcessResult response;
#ifdef OBS_ORIGINAL
  // Match WebSocketServer::onMessage before its call to ProcessMessage.
  auto request = binary ? json::from_msgpack(bytes.begin(), bytes.end(), true, false)
                        : json::parse(bytes, nullptr, false);
  if (!request.is_object() ||
      (!session->IsIdentified() && request.contains("request-type")) ||
      !request.contains("op") || !request["op"].is_number())
    throw std::runtime_error("Invalid benchmark input");
  server.ProcessMessage(session, response, request["op"], request["d"]);
  if (response.closeCode != WebSocketCloseCode::DontClose || response.result.is_null())
    throw std::runtime_error("Unexpected close or missing reply");
  // Keep the output in the native wire container. No string copy for binary data.
  if (binary) return std::variant<Bytes, std::string>(json::to_msgpack(response.result));
  return std::variant<Bytes, std::string>(response.result.dump());
#elif defined(OBS_JSON_BRIDGE)
  if (binary) {
    auto decoded = ObsWebSocket::Protocol::MsgPack::DecodeToJson(bytes);
    if (!decoded) throw std::runtime_error("Bad MessagePack input");
    server.HandleWireMessage(session, response, *decoded);
  } else {
    server.HandleWireMessage(session, response, bytes);
  }
  if (response.closeCode != WebSocketCloseCode::DontClose || response.resultJson.empty())
    throw std::runtime_error("Unexpected close or missing reply");
  if (binary) {
    auto encoded = ObsWebSocket::Protocol::MsgPack::EncodeFromJson(response.resultJson);
    if (!encoded) throw std::runtime_error("Bad MessagePack output");
    return std::variant<Bytes, std::string>(std::move(*encoded));
  }
  return std::variant<Bytes, std::string>(std::move(response.resultJson));
#else
  server.HandleWireMessage(session, response, bytes);
  if (response.closeCode != WebSocketCloseCode::DontClose || response.resultPayload.empty())
    throw std::runtime_error("Unexpected close or missing reply");
  return std::variant<Bytes, std::string>(std::move(response.resultPayload));
#endif
}
}  // namespace

int main(int argc, char** argv) {
  const int count = argc == 2 ? std::atoi(argv[1]) : 0;
  if (count < 1) return 2;
  MockObs::Reset();
  auto server = GetWebSocketServer();
  std::string format, hex;
  while (std::cin >> format >> hex) {
    auto session = std::make_shared<WebSocketSession>();
    const bool binary = format == "msgpack";
    session->SetIsIdentified(true);
    session->SetEncoding(binary ? WebSocketServer::MsgPack : WebSocketServer::Json);
    std::string input;
    for (size_t i = 0; i < hex.size(); i += 2)
      input += static_cast<char>(std::stoi(hex.substr(i, 2), nullptr, 16));
    auto sample = [&] { return call(*server, session, input, binary); };
    auto first = sample();
    std::size_t sum = 0;
    for (int i = 0; i < 250; ++i) sample();
    auto start = std::chrono::steady_clock::now();
    for (int i = 0; i < count; ++i) {
      auto output = sample();
      sum += std::visit([](const auto& data) { return data.size(); }, output);
    }
    const auto elapsed = std::chrono::steady_clock::now() - start;
    std::cout << std::chrono::duration<double, std::nano>(elapsed).count() / count
              << ' ' << sum << ' ';
    std::visit([](const auto& data) {
      const char* digits = "0123456789abcdef";
      for (unsigned char c : data) std::cout << digits[c / 16] << digits[c % 16];
    }, first);
    std::cout << '\n';
  }
  server.reset();
  MockObs::Shutdown();
}
