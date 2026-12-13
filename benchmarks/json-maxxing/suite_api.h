#pragma once
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct SuitePaths {
  const char* citm_json;
  const char* canada_json;
  const char* licenses_json;
  const char* data_dir;
} SuitePaths;

typedef struct SuiteCaseInfo {
  const char* name;
  const char* category;   // "official", "synthetic", "consumer"
  const char* consumer;   // "official", "synthetic", "slang", "fanuc", "wolf", "moqx", "holoscan"
  const char* direction;  // "read" or "write"
  double bytes_per_iter;  // JSON bytes processed per iteration (>0 for MB/s)
  const char* golden_hex; // 16-char FNV-1a-64 hex of canonical serialized output
  int ok;
} SuiteCaseInfo;

int suite_init(const SuitePaths* paths);
const char* suite_last_error(void);
int suite_count(void);
SuiteCaseInfo suite_info(int idx);
uint64_t suite_run(int idx, int iters);

#ifdef __cplusplus
}
#endif
