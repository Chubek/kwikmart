#include "kwik_pos.h"

#include <cstdint>
#include <iostream>
#include <sstream>
#include <string>

int
main ()
{
  std::string line, sale, extra;
  unsigned bags;
  std::int64_t discount, bag_fee;
  if (!std::getline (std::cin, line))
    return 2;
  std::istringstream terms (line);
  if (!(terms >> sale >> discount >> bags >> bag_fee) || terms >> extra)
    return 2;

  km_pos_cart cart;
  if (km_pos_init (&cart, sale.c_str ()) != KM_POS_OK
      || km_pos_bags (&cart, bags, bag_fee) != KM_POS_OK)
    return 2;

  while (std::getline (std::cin, line))
    {
      std::istringstream scan (line);
      std::string tag, sku;
      std::int64_t cents;
      if (!(scan >> tag >> sku >> cents) || scan >> extra)
        return 2;
      const auto status
          = km_pos_rfid (&cart, tag.c_str (), 1, sku.c_str (), cents);
      if (status != KM_POS_OK && status != KM_POS_DUPLICATE)
        return 2;
    }

  km_pos_quote quote;
  if (!std::cin.eof () || !cart.tag_count
      || km_pos_discount (&cart, discount) != KM_POS_OK
      || km_pos_totals (&cart, &quote) != KM_POS_OK)
    return 2;
  std::cout << quote.merchandise_cents << ' ' << quote.discount_cents << ' '
            << quote.bag_cents << ' ' << quote.due_cents << ' '
            << cart.tag_count << '\n';
  return std::cout ? 0 : 1;
}
