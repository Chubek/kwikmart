#include "inventory.hpp"
#include <iostream>
#include <limits>
#include <stdexcept>

using namespace kwikmart::inventory;

void check(bool good) {
    if (!good) throw std::runtime_error("inventory conformance test failed");
}
template<typename E, typename F> void reject(F attempt) {
    try { attempt(); }
    catch (const E&) { return; }
    throw std::runtime_error("inventory accepted invalid input");
}

int main() {
    check(categorize("APPLE PIE", Kind::gfr).department == Department::bakery);
    check(categorize("FROZEN chicken", Kind::gfr).department == Department::grocery);
    check(categorize("whole chicken", Kind::gfr).department == Department::butchery);
    check(categorize("fresh apple", Kind::gfr).department == Department::produce);
    check(!categorize("chicken tomato", Kind::gfr).matched_rule);
    check(!categorize("pineapple", Kind::gfr).matched_rule); // exact tokens, not substrings
    check(categorize("bakery bench cleaner", Kind::gnfr).department == Department::operations);

    Ledger l;
    l.register_item({"APPLE", Kind::gfr, Department::produce});
    l.register_item({"ROLL", Kind::gfr, Department::bakery});
    l.register_item({"MEAT", Kind::gfr, Department::butchery});
    l.register_item({"SALT", Kind::gfr, Department::grocery});
    l.register_item({"CLEAN", Kind::gnfr, Department::bakery});
    l.register_item({"APPLE", Kind::gfr, Department::produce});
    reject<std::logic_error>([&] { l.register_item({"APPLE", Kind::gnfr, Department::bakery}); });
    reject<std::invalid_argument>([&] { l.register_item({"bad sku", Kind::gfr, Department::grocery}); });
    reject<std::out_of_range>([&] { l.balance("unknown"); });

    const Event receipt{"rx-01", "APPLE", Operation::receive, 12};
    check(l.apply(receipt) == Apply::recorded && l.apply(receipt) == Apply::duplicate);
    reject<std::logic_error>([&] { l.apply({"rx-01", "APPLE", Operation::receive, 13}); });
    l.apply({"rx-02", "ROLL", Operation::receive, 5});
    l.apply({"rx-03", "CLEAN", Operation::receive, 4});
    l.apply({"use-01", "CLEAN", Operation::consume, 2});
    reject<std::logic_error>([&] { l.apply({"bad-01", "CLEAN", Operation::sale, 1}); });
    reject<std::logic_error>([&] { l.apply({"bad-01", "CLEAN", Operation::refill, 1}); });
    reject<std::domain_error>([&] { l.apply({"bad-01", "ROLL", Operation::refill, 6}); });
    check(l.balance("ROLL").backroom == 5 && l.journal().size() == 4);
    l.apply({"bad-01", "ROLL", Operation::refill, 1}); // failed event did not consume ID

    const std::vector<Shelf> planogram{
        {"ROLL", Department::bakery, "B-01", 8, 10},
        {"APPLE", Department::produce, "P-01", 7, 10},
        {"MEAT", Department::butchery, "M-01", 3, 6},
        {"SALT", Department::grocery, "G-01", 0, 6},
    };
    const auto p = plan_refills(l, planogram);
    check(p.tasks.size() == 2 && p.tasks[0].sku == "APPLE" && p.tasks[0].quantity == 7);
    check(p.tasks[1].sku == "ROLL" && p.tasks[1].quantity == 4 && p.tasks[1].shortfall == 3);
    check(p.shortages.size() == 2 && p.shortages[0].sku == "MEAT" && p.shortages[0].quantity == 0);
    reject<std::logic_error>([&] { plan_refills(l, {planogram[0], planogram[0]}); });
    reject<std::logic_error>([&] { plan_refills(l, {{"CLEAN", Department::bakery, "B-05", 4, 5}}); });
    reject<std::logic_error>([&] { plan_refills(l, {{"ROLL", Department::produce, "B-05", 4, 5}}); });
    reject<std::invalid_argument>([&] { plan_refills(l, {{"ROLL", Department::bakery, "B-05", 8, 5}}); });
    l.apply({"movement", "APPLE", Operation::refill, p.tasks[0].quantity});
    l.apply({"sale", "APPLE", Operation::sale, 2});
    l.apply({"waste-s", "APPLE", Operation::discard_shelf, 1});
    l.apply({"waste-b", "APPLE", Operation::discard_backroom, 1});
    check(l.balance("APPLE").shelf == 4 && l.balance("APPLE").backroom == 4);

    const auto r = recommend(l, {"APPLE", 3, 2, 2, 2, 0, 6});
    check(r.triggered && r.trigger == 8 && r.order_up_to == 14 && r.supplier_units == 6);
    check(recommend(l, {"APPLE", 3, 2, 3, 2, 0, 6}).supplier_units == 12);
    check(!recommend(l, {"APPLE", 3, 2, 3, 2, 1, 6}).triggered);
    check(recommend(l, {"CLEAN", 1, 2, 2, 0, 0, 1}).kind == Kind::gnfr);
    reject<std::invalid_argument>([&] { recommend(l, {"APPLE", 1, 1, 1, 1, 1, 0}); });
    constexpr auto max = std::numeric_limits<Units>::max();
    reject<std::overflow_error>([&] { recommend(l, {"APPLE", max, 2, 0, 0, 0, 1}); });
    reject<std::overflow_error>([&] { recommend(l, {"APPLE", max, 1, 0, 0, 0, max / 2 + 1}); });
    l.apply({"max", "SALT", Operation::receive, max});
    l.apply({"max-to-shelf", "SALT", Operation::refill, 1});
    reject<std::overflow_error>([&] { l.apply({"overflow", "SALT", Operation::receive, 1}); });
    check(l.balance("SALT").shelf == 1 && l.balance("SALT").backroom == max - 1);

    Ledger replay;
    for (const auto& id : {"APPLE", "ROLL", "MEAT", "SALT", "CLEAN"}) replay.register_item(l.item(id));
    for (const auto& event : l.journal()) replay.apply(event);
    check(replay.balance("APPLE").shelf == 4 && replay.balance("CLEAN").backroom == 2);
    std::cout << "inventory/stocking tests passed\n";
}
