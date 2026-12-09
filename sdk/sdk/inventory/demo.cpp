#include "inventory.hpp"
#include <iostream>

using namespace kwikmart::inventory;

int main() {
    Ledger ledger;
    auto apples = categorize("Braeburn apple", Kind::gfr);
    ledger.register_item({"APPLE", apples.kind, apples.department});
    ledger.register_item({"CLEANER", Kind::gnfr, Department::operations});
    ledger.apply({"delivery-1", "APPLE", Operation::receive, 18});
    ledger.apply({"delivery-2", "CLEANER", Operation::receive, 8});
    ledger.apply({"consume-1", "CLEANER", Operation::consume, 2});
    const auto plan = plan_refills(ledger, {{"APPLE", Department::produce, "P-01", 12, 16}});
    for (const auto& task : plan.tasks) {
        ledger.apply({"refill-1", task.sku, Operation::refill, task.quantity});
        std::cout << name(task.department) << ' ' << task.location << ": refill " << task.quantity << '\n';
    }
    ledger.apply({"receipt-1", "APPLE", Operation::sale, 4});
    auto order = recommend(ledger, {"APPLE", 6, 2, 2, 3, 0, 6});
    std::cout << order.sku << ": " << order.supplier_packs << " supplier packs / "
              << order.supplier_units << " units\n";
    return (ledger.balance("CLEANER").backroom == 6 && order.supplier_units == 18) ? 0 : 1;
}
