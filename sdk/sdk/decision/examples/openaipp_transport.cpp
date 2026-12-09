// Optional, opt-in adapter. The caller must pass the redacted llm_request
// bytes and validate the returned envelope with the same decision contract.
#include <OpenAI.hpp>

#include <stdexcept>
#include <string>
#include <utility>

namespace kwikmart_example {
std::string openaipp_chat(const std::string &trusted_https_base_v1,
                          const std::string &api_key,
                          std::string redacted_request,
                          bool allow_remote) {
  if (!allow_remote || !trusted_https_base_v1.starts_with("https://"))
    throw std::invalid_argument("explicit opt-in and trusted HTTPS base required");
  if (api_key.empty() || api_key.find_first_of("\r\n") != std::string::npos ||
      redacted_request.empty() || redacted_request.size() > 4096)
    throw std::invalid_argument("invalid credentials or request");

  // Initialize all fields explicitly; do not rely on process environment
  // defaults. The provider URL ends in /v1, without a trailing slash.
  openapipp::high::ClientConfig cfg{trusted_https_base_v1, api_key, "", "",
                                   "kwikmart-decision-sdk", 8};
  openapipp::high::Client client(std::move(cfg));
  std::string reply = client.chat_completions_create_json(std::move(redacted_request)).json;
  if (reply.size() > 32'768)
    throw std::length_error("provider response exceeds the validation limit");
  return reply;
}
}
