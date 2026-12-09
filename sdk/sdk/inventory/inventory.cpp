#include "inventory.hpp"

#include <algorithm>
#include <initializer_list>
#include <limits>
#include <set>
#include <stdexcept>
#include <utility>

namespace kwikmart::inventory {
namespace {

bool ascii_alpha(char c) {
    return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z');
}
bool ascii_digit(char c) { return c >= '0' && c <= '9'; }

Units plus(Units a, Units b) {
    if (b > std::numeric_limits<Units>::max() - a)
        throw std::overflow_error("inventory unit total exceeds int64");
    return a + b;
}

Units times(Units a, Units b) {
    if (a && b > std::numeric_limits<Units>::max() / a)
        throw std::overflow_error("inventory unit product exceeds int64");
    return a * b;
}

Units remove(Units amount, Units quantity) {
    if (amount < quantity) throw std::domain_error("insufficient stock");
    return amount - quantity;
}

bool valid_kind(Kind k) { return k == Kind::gfr || k == Kind::gnfr; }
bool department_valid(Department d) {
    switch (d) {
        case Department::bakery: case Department::butchery: case Department::produce:
        case Department::grocery: case Department::operations: return true;
    }
    return false;
}

bool same(const Event& a, const Event& b) {
    return a.sku == b.sku && a.operation == b.operation && a.quantity == b.quantity;
}

void validate_sku(std::string_view sku) {
    if (!valid_identifier(sku)) throw std::invalid_argument("invalid SKU");
}

} // namespace

bool valid_identifier(std::string_view s) {
    if (s.empty() || s.size() > 96) return false;
    return std::all_of(s.begin(), s.end(), [](char c) {
        return ascii_alpha(c) || ascii_digit(c) || c == '_' || c == '-' || c == '.';
    });
}

const char* name(Department d) {
    switch (d) {
        case Department::bakery: return "bakery";
        case Department::butchery: return "butchery";
        case Department::produce: return "produce";
        case Department::grocery: return "grocery";
        case Department::operations: return "operations";
    }
    throw std::invalid_argument("invalid department");
}

Category categorize(std::string_view description, Kind kind) {
    if (!valid_kind(kind)) throw std::invalid_argument("invalid stock kind");
    if (kind == Kind::gnfr) return {kind, Department::operations, true};
    std::set<std::string> tokens;
    std::string word;
    for (char c : description) {
        if (ascii_alpha(c)) word += (c >= 'A' && c <= 'Z') ? static_cast<char>(c + 'a' - 'A') : c;
        else if (!word.empty()) { tokens.insert(std::move(word)); word.clear(); }
    }
    if (!word.empty()) tokens.insert(std::move(word));

    const auto contains_any = [&](std::initializer_list<const char*> words) {
        return std::any_of(words.begin(), words.end(), [&](const char* w) { return tokens.count(w) != 0; });
    };
    // Specific preparation outranks ingredient matches: e.g. "apple pie"
    // is bakery while "apple" is produce. Ambiguous multi-department labels
    // are intentionally put in the review bucket rather than guessed.
    if (contains_any({"frozen", "canned", "dried", "packaged", "bottled"}))
        return {kind, Department::grocery, true};
    if (contains_any({"bread", "rolls", "bun", "cake", "croissant", "pie", "pastry", "bagel"}))
        return {kind, Department::bakery, true};
    const bool meat = contains_any({"beef", "pork", "chicken", "veal", "lamb", "steak", "sausage"});
    const bool produce = contains_any({"lettuce", "apple", "banana", "carrot", "tomato",
                                      "potato", "fruit", "vegetable", "cucumber"});
    if (meat && produce) return {kind, Department::grocery, false};
    if (meat) return {kind, Department::butchery, true};
    if (produce) return {kind, Department::produce, true};
    return {kind, Department::grocery, contains_any({"rice", "pasta", "cereal", "tea", "coffee", "salt"})};
}

void Ledger::register_item(const Item& definition) {
    validate_sku(definition.sku);
    if (!valid_kind(definition.kind) || !department_valid(definition.department) ||
        (definition.kind == Kind::gfr && definition.department == Department::operations))
        throw std::invalid_argument("invalid item department or kind");
    const auto [it, inserted] = entries_.try_emplace(definition.sku, Entry{definition, {}});
    if (!inserted &&
        (it->second.item.kind != definition.kind || it->second.item.department != definition.department))
        throw std::logic_error("SKU is already registered with different metadata");
}

const Item& Ledger::item(std::string_view sku) const {
    const auto it = entries_.find(sku);
    if (it == entries_.end()) throw std::out_of_range("unknown SKU");
    return it->second.item;
}

Balance Ledger::balance(std::string_view sku) const {
    const auto it = entries_.find(sku);
    if (it == entries_.end()) throw std::out_of_range("unknown SKU");
    return it->second.balance;
}

Apply Ledger::apply(const Event& e) {
    if (!valid_identifier(e.id) || e.quantity <= 0) throw std::invalid_argument("invalid event ID or amount");
    if (const auto it = ids_.find(e.id); it != ids_.end()) {
        if (!same(journal_[it->second], e)) throw std::logic_error("conflicting inventory event ID");
        return Apply::duplicate;
    }
    const auto found = entries_.find(e.sku);
    if (found == entries_.end()) throw std::out_of_range("unknown SKU");
    auto& entry = found->second;
    auto b = entry.balance;
    const bool resale = entry.item.kind == Kind::gfr;
    switch (e.operation) {
        case Operation::receive: b.backroom = plus(b.backroom, e.quantity); break;
        case Operation::sale:
            if (!resale) throw std::logic_error("GNFR cannot be sold");
            b.shelf = remove(b.shelf, e.quantity);
            break;
        case Operation::consume:
            if (resale) throw std::logic_error("use sale or discard for GFR");
            b.backroom = remove(b.backroom, e.quantity);
            break;
        case Operation::refill:
            if (!resale) throw std::logic_error("GNFR cannot be moved to a sales shelf");
            b.backroom = remove(b.backroom, e.quantity);
            b.shelf = plus(b.shelf, e.quantity);
            break;
        case Operation::discard_shelf: b.shelf = remove(b.shelf, e.quantity); break;
        case Operation::discard_backroom: b.backroom = remove(b.backroom, e.quantity); break;
        default: throw std::invalid_argument("invalid inventory operation");
    }
    (void)plus(b.shelf, b.backroom);
    const auto id = ids_.emplace(e.id, journal_.size()).first;
    try {
        journal_.push_back(e);
    } catch (...) {
        ids_.erase(id);
        throw;
    }
    entry.balance = b;
    return Apply::recorded;
}

Reorder recommend(const Ledger& ledger, const ReorderInput& input) {
    if (input.average_daily_units < 0 || input.lead_days < 0 || input.review_days < 0 ||
        input.safety_units < 0 || input.open_order_units < 0 || input.pack_size <= 0)
        throw std::invalid_argument("invalid reorder assumptions");
    const auto& item = ledger.item(input.sku);
    const auto b = ledger.balance(input.sku);
    const auto position = plus(plus(b.shelf, b.backroom), input.open_order_units);
    const auto trigger = plus(times(input.average_daily_units, input.lead_days), input.safety_units);
    const auto target = plus(trigger, times(input.average_daily_units, input.review_days));
    const bool triggered = position <= trigger && position < target;
    const auto deficit = triggered ? target - position : 0;
    const auto packs = plus(deficit / input.pack_size, deficit % input.pack_size != 0 ? 1 : 0);
    return {input.sku, item.kind, item.department, trigger, target, packs,
            times(packs, input.pack_size), triggered};
}

RefillPlan plan_refills(const Ledger& ledger, const std::vector<Shelf>& shelves) {
    RefillPlan result;
    std::set<std::string> seen_skus, seen_locations;
    for (const auto& shelf : shelves) {
        if (!valid_identifier(shelf.location) || shelf.target < 0 || shelf.capacity <= 0 ||
            shelf.target > shelf.capacity)
            throw std::invalid_argument("invalid shelf target, capacity or location");
        if (!seen_skus.insert(shelf.sku).second || !seen_locations.insert(shelf.location).second)
            throw std::logic_error("planogram SKU or location is duplicated");
        const auto& item = ledger.item(shelf.sku);
        if (item.kind != Kind::gfr || shelf.department != item.department)
            throw std::logic_error("planogram requires GFR in its registered department");
        const auto balance = ledger.balance(shelf.sku);
        if (balance.shelf >= shelf.target) continue;
        const auto deficit = shelf.target - balance.shelf;
        const auto quantity = std::min(balance.backroom, deficit);
        const RefillTask task{shelf.sku, shelf.department, shelf.location, quantity, deficit - quantity};
        if (task.quantity) result.tasks.push_back(task);
        if (task.shortfall) result.shortages.push_back(task);
    }
    std::sort(result.tasks.begin(), result.tasks.end(), [](const auto& a, const auto& b) {
        const auto ad = a.shortfall + a.quantity, bd = b.shortfall + b.quantity;
        return ad == bd ? a.sku < b.sku : ad > bd;
    });
    std::sort(result.shortages.begin(), result.shortages.end(), [](const auto& a, const auto& b) {
        return a.shortfall == b.shortfall ? a.sku < b.sku : a.shortfall > b.shortfall;
    });
    return result;
}

} // namespace kwikmart::inventory
