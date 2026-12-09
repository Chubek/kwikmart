#include "inventory.hpp"
extern "C" {
#include "kwik_pos.h"
}

#include <charconv>
#include <iostream>
#include <stdexcept>
#include <string_view>

using namespace kwikmart::inventory;

static void require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}
static km_pos_status accept(void*, const char*, int64_t due, int64_t offered) {
    return offered >= due ? KM_POS_OK : KM_POS_DECLINED;
}
int main(int argc, char** argv) try {
    require(argc == 2, "expected the Python receiving draft's quantity");
    Units units{};
    std::string_view input(argv[1]);
    const auto parsed = std::from_chars(input.data(), input.data() + input.size(), units);
    require(parsed.ec == std::errc{} && parsed.ptr == input.data() + input.size() && units >= 2,
            "invalid demo quantity");

    Ledger ledger;
    ledger.register_item({"APPLE", Kind::gfr, Department::produce});
    // Demo explicitly promotes the accepted goods to a stock event. A real
    // approved receiving transaction does this once; claims stay separate.
    ledger.apply({"receive-demo", "APPLE", Operation::receive, units});
    ledger.apply({"refill-demo", "APPLE", Operation::refill, units});
    km_pos_cart sale;
    require(km_pos_init(&sale, "receipt-demo") == KM_POS_OK, "initialization failed");
    require(km_pos_rfid(&sale, "tag-A", 1, "APPLE", 129) == KM_POS_OK, "scan failed");
    require(km_pos_rfid(&sale, "tag-A", 1, "APPLE", 129) == KM_POS_DUPLICATE,
            "duplicate RFID tag must not count twice");
    require(km_pos_rfid(&sale, "tag-B", 1, "APPLE", 129) == KM_POS_OK, "scan failed");
    require(km_pos_pay(&sale, 300, accept, nullptr) == KM_POS_OK, "test tender declined");
    const Event sold{"receipt-demo-APPLE", "APPLE", Operation::sale, sale.lines[0].quantity};
    require(ledger.apply(sold) == Apply::recorded, "initial stock post failed");
    require(ledger.apply(sold) == Apply::duplicate, "stock post retry was not idempotent");
    km_pos_quote quote{};
    require(km_pos_totals(&sale, &quote) == KM_POS_OK && quote.due_cents == 258, "total mismatch");
    std::cout << "received=" << units << " sold=" << sold.quantity
              << " stock=" << ledger.balance("APPLE").shelf << " total_cents=" << quote.due_cents << '\n';
    return 0;
} catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
}
