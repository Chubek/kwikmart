#include "inventory.hpp"

#include <charconv>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <system_error>
#include <utility>

namespace
{

using namespace kwikmart::inventory;

Kind
parse_kind (std::string_view kind)
{
  if (kind == "gfr")
    return Kind::gfr;
  if (kind == "gnfr")
    return Kind::gnfr;
  throw std::invalid_argument ("expected stock kind gfr or gnfr");
}

std::pair<std::string_view, std::string_view>
tokens (std::string_view line)
{
  const auto space = line.find (' ');
  if (space == std::string_view::npos || space == 0
      || space + 1 == line.size ()
      || line.find (' ', space + 1) != std::string_view::npos)
    throw std::invalid_argument ("expected two tokens separated by one space");
  return { line.substr (0, space), line.substr (space + 1) };
}

Units
replay (std::istream &input)
{
  std::string line;
  if (!std::getline (input, line) || input.eof ())
    throw std::invalid_argument ("expected a newline-terminated kind and SKU");

  const auto [kind_token, sku_token] = tokens (line);
  const Kind kind = parse_kind (kind_token);
  const Department department
      = kind == Kind::gfr ? Department::grocery : Department::operations;
  const std::string sku (sku_token);
  Ledger ledger;
  ledger.register_item ({ sku, kind, department });

  while (std::getline (input, line))
    {
      if (input.eof ())
        throw std::invalid_argument ("expected a newline-terminated receipt");
      const auto [operation_id, quantity_token] = tokens (line);
      Units quantity = 0;
      const auto end = quantity_token.data () + quantity_token.size ();
      const auto result
          = std::from_chars (quantity_token.data (), end, quantity);
      if (result.ec != std::errc{} || result.ptr != end || quantity <= 0)
        throw std::invalid_argument (
            "expected a positive quantity in the inventory unit range");
      if (ledger.apply ({ std::string (operation_id), sku, Operation::receive,
                          quantity })
          == Apply::duplicate)
        throw std::invalid_argument ("duplicate inventory event ID");
    }
  if (!input.eof ())
    throw std::invalid_argument ("could not read receipt line");
  return ledger.balance (sku).backroom;
}

void
propose_category (std::istream &input, std::ostream &output)
{
  std::string kind, description;
  if (!std::getline (input, kind) || !std::getline (input, description)
      || input.peek () != std::char_traits<char>::eof ())
    throw std::invalid_argument ("expected stock kind and description");
  const auto category = categorize (description, parse_kind (kind));
  output << name (category.department) << ' ' << category.matched_rule << '\n';
}

void
propose_order (std::istream &input, std::ostream &output)
{
  std::string kind, sku, extra;
  Units on_hand;
  ReorderInput request;
  if (!(input >> kind >> sku >> on_hand >> request.average_daily_units
        >> request.lead_days >> request.review_days >> request.safety_units
        >> request.open_order_units >> request.pack_size)
      || on_hand < 0 || input >> extra)
    throw std::invalid_argument ("invalid reorder snapshot");
  request.sku = sku;
  const auto stock_kind = parse_kind (kind);
  Ledger ledger;
  ledger.register_item ({ sku, stock_kind,
                          stock_kind == Kind::gfr ? Department::grocery
                                                  : Department::operations });
  // The supplier compares the store total, independent of shelf placement.
  if (on_hand)
    ledger.apply ({ "snapshot", sku, Operation::receive, on_hand });
  const auto proposal = recommend (ledger, request);
  output << proposal.trigger << ' ' << proposal.order_up_to << ' '
         << proposal.supplier_packs << ' ' << proposal.supplier_units << '\n';
}

} // namespace

int
main (int argc, char **argv)
{
  try
    {
      std::ios::sync_with_stdio (false);
      std::cin.exceptions (std::ios::badbit);
      if (argc == 1)
        std::cout << replay (std::cin) << '\n';
      else if (argc == 2 && std::string_view (argv[1]) == "categorize")
        propose_category (std::cin, std::cout);
      else if (argc == 2 && std::string_view (argv[1]) == "reorder")
        propose_order (std::cin, std::cout);
      else
        throw std::invalid_argument ("unknown inventory bridge command");
      if (!(std::cout << std::flush))
        throw std::runtime_error ("could not write inventory result");
      return 0;
    }
  catch (const std::length_error &error)
    {
      std::cerr << "inventory bridge: " << error.what () << '\n';
      return 1;
    }
  catch (const std::logic_error &error)
    {
      std::cerr << "inventory bridge: " << error.what () << '\n';
      return 2;
    }
  catch (const std::overflow_error &error)
    {
      std::cerr << "inventory bridge: " << error.what () << '\n';
      return 2;
    }
  catch (const std::exception &error)
    {
      std::cerr << "inventory bridge: " << error.what () << '\n';
      return 1;
    }
}
