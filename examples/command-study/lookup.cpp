#include <algorithm>
#include <cstdint>
#include <iostream>
#include <vector>

int main() {
    std::uint32_t items = 0, queries = 0;
    if (!(std::cin >> items >> queries) || items == 0 || items > 1'000'000 || queries == 0)
        return 1;
    std::vector<std::uint32_t> keys(items);
    for (std::uint32_t i = 0; i < items; ++i) keys[i] = 2 * i;

    std::uint32_t state = 17;
    std::uint64_t matches = 0, checksum = 0;
    for (std::uint32_t i = 0; i < queries; ++i) {
        state = state * 1664525U + 1013904223U;
        const auto key = state % (2 * items);
        if (std::binary_search(keys.begin(), keys.end(), key)) {
            ++matches;
            checksum += key;
        }
    }
    std::cout << matches << ' ' << checksum << '\n';
}
