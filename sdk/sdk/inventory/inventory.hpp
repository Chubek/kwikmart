#ifndef KWIKMART_INVENTORY_HPP
#define KWIKMART_INVENTORY_HPP

#include <cstdint>
#include <map>
#include <string>
#include <string_view>
#include <vector>

namespace kwikmart::inventory {

using Units = std::int64_t;

enum class Kind { gfr, gnfr };
enum class Department { bakery, butchery, produce, grocery, operations };
enum class Operation { receive, sale, consume, refill, discard_shelf, discard_backroom };

struct Category {
    Kind kind;
    Department department;
    bool matched_rule; // false means default routing; caller should review
};

// Deterministic keyword routing. Kind is caller-supplied, never guessed.
Category categorize(std::string_view description, Kind kind);
const char* name(Department);
bool valid_identifier(std::string_view); // ASCII letters, numbers, '.', '_', '-'

struct Item {
    std::string sku;
    Kind kind;
    Department department;
};

struct Balance {
    Units shelf = 0;
    Units backroom = 0;
};

struct Event {
    std::string id;
    std::string sku;
    Operation operation;
    Units quantity; // Positive integral units in the item's canonical stock unit
};

enum class Apply { recorded, duplicate };

// One outlet's ledger. Callers serialize access and persist/replay the
// catalog and journal themselves. Querying an unknown SKU throws.
class Ledger {
public:
    void register_item(const Item&);
    Apply apply(const Event&);
    const Item& item(std::string_view sku) const;
    Balance balance(std::string_view sku) const;
    const std::vector<Event>& journal() const noexcept { return journal_; }

private:
    struct Entry { Item item; Balance balance; };
    std::map<std::string, Entry, std::less<>> entries_;
    std::map<std::string, std::size_t, std::less<>> ids_;
    std::vector<Event> journal_;
};

struct ReorderInput {
    std::string sku;
    Units average_daily_units;
    Units lead_days;
    Units review_days;
    Units safety_units;
    Units open_order_units;
    Units pack_size;
};

struct Reorder {
    std::string sku;
    Kind kind;
    Department department;
    Units trigger;          // lead-day demand plus safety
    Units order_up_to;      // trigger plus review-day demand
    Units supplier_packs;   // zero if above trigger
    Units supplier_units;   // pack-rounded, checked
    bool triggered;
};

Reorder recommend(const Ledger&, const ReorderInput&);

struct Shelf {
    std::string sku;
    Department department;
    std::string location; // One unique shelf location identifier in this plan
    Units target;
    Units capacity;
};

struct RefillTask {
    std::string sku;
    Department department;
    std::string location;
    Units quantity;
    Units shortfall; // Quantity still missing after the proposed refill
};

struct RefillPlan {
    std::vector<RefillTask> tasks; // One per SKU, largest deficit first
    std::vector<RefillTask> shortages; // Remaining deficits, including no backroom stock
};

// Read-only; revalidate against current stock before applying a refill event.
// Throws for invalid locations, duplicate SKUs/locations, or GNFR items.
RefillPlan plan_refills(const Ledger&, const std::vector<Shelf>&);

} // namespace kwikmart::inventory

#endif
