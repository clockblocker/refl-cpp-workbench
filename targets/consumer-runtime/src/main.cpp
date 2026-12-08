#include "bench_common.hpp"

#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <string>

int main(int argc, char** argv) {
    try {
        bool do_bench = false;
        for (int i = 1; i < argc; ++i) {
            if (std::string(argv[i]) == "--bench") {
                do_bench = true;
            }
        }

        wb_consumer::BenchOutput out{};
#ifdef WB_HAS_MOQX
        wb_consumer::run_moqx(do_bench, out);
#endif
#ifdef WB_HAS_SLANG
        wb_consumer::run_slang(do_bench, out);
#endif
#ifdef WB_HAS_FANUC
        wb_consumer::run_fanuc(do_bench, out);
#endif
#ifdef WB_HAS_WOLF
        wb_consumer::run_wolf(do_bench, out);
#endif

        if (out.golden.empty()) {
            throw std::runtime_error("no consumer workloads were enabled at configure time");
        }

        if (do_bench) {
            std::cout << "WB_JSON:{\"metrics\":{";
            for (std::size_t i = 0; i < out.metrics.size(); ++i) {
                if (i > 0) std::cout << ",";
                std::cout << "\"" << out.metrics[i].first << "\":" << std::fixed
                          << std::setprecision(4) << out.metrics[i].second;
            }
            std::cout << "},\"golden\":{";
            for (std::size_t i = 0; i < out.golden.size(); ++i) {
                if (i > 0) std::cout << ",";
                std::cout << "\"" << out.golden[i].first << "\":\"" << out.golden[i].second << "\"";
            }
            std::cout << "}}\n";
        }
        return 0;
    } catch (const std::exception& ex) {
        std::cerr << "FATAL: " << ex.what() << "\n";
        return 1;
    }
}
