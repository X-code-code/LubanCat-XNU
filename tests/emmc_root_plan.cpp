// Host-only integration check. Parse the exact header emitted by UniXNU.
#include "RootManifest.h"
#include <openssl/sha.h>
#include <cstdio>
#include <fstream>

int main(int argc, char **argv) {
  if (argc != 2) return 2;
  std::ifstream file(argv[1], std::ios::binary | std::ios::ate);
  const std::streamoff size = file.tellg();
  uint8_t page[emmc::kRootManifestBytes];
  if (size < 0 || !file.seekg(0).read(reinterpret_cast<char *>(page), sizeof(page))) return 2;
  emmc::RootManifest manifest{};
  auto parse = [&](uint64_t capacity) {
    return emmc::parseRootManifest(page, capacity, SHA256, manifest);
  };
  if (parse(size) != emmc::kRootOk || manifest.imageBytes != static_cast<uint64_t>(size)) return 3;
  emmc::RootPlan plan{};
  if (!emmc::buildRootPlan(manifest, plan) || plan.count != manifest.count) return 4;
  for (unsigned i = 0; i < plan.count; ++i)
    std::puts(manifest.window[plan.order[i]].name);
  if (parse(size - 512) != emmc::kRootBadBounds) return 5;
  page[sizeof(page) - 1] ^= 1;
  return parse(size) == emmc::kRootBadDigest ? 0 : 6;
}
