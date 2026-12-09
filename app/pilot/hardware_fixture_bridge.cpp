// Offline fixture subprocess. Its caller owns authorization and persistence.
#include "kwik_dispenser_fixture.h"
#include "printer/kwik_printer_fixture.h"

#include <cstdint>
#include <iostream>
#include <memory>
#include <string_view>

int
main (int argc, char **argv)
{
  if (argc != 7)
    return 2;
  const std::string_view kind (argv[1]), mode (argv[2]);
  const auto store = argv[3], lane = argv[4], device = argv[5], job = argv[6];
  km_hw_dispense_result result { KM_HW_UNCERTAIN, 0 };
  if (kind == "receipt" || kind == "bag-print")
    {
      km_printer_fixture_reply reply = KM_PRINTER_ACK;
      if (mode == "lost")
        reply = KM_PRINTER_LOST_ACK;
      else if (mode == "offline")
        reply = KM_PRINTER_OFFLINE_BEFORE_DISPATCH;
      else if (mode != "ok")
        return 2;
      char payload[4097];
      std::cin.read (payload, sizeof payload);
      if (!std::cin.eof () || std::cin.bad () || std::cin.gcount () < 1)
        return 2;
      const km_hw_print_job intent {
        store, lane, device, job, reinterpret_cast<const std::uint8_t *> (payload),
        static_cast<std::size_t> (std::cin.gcount ())
      };
      std::unique_ptr<km_printer_fixture, decltype (&km_printer_fixture_destroy)>
          fixture (km_printer_fixture_create (), km_printer_fixture_destroy);
      if (!fixture)
        return 1;
      km_printer_fixture_next_reply (fixture.get (), reply);
      const auto adapter = km_printer_fixture_adapter (fixture.get ());
      result.status = km_hw_print (&adapter, &intent);
    }
  else if (kind == "bag-dispense")
    {
      km_dispenser_fixture_mode behavior = KM_DISPENSER_COMPLETE;
      if (mode == "lost")
        behavior = KM_DISPENSER_LOST_ACK;
      else if (mode == "jam")
        behavior = KM_DISPENSER_JAM_BEFORE_FIRST;
      else if (mode != "ok" && mode != "offline")
        return 2;
      if (std::cin.peek () != std::char_traits<char>::eof () || std::cin.bad ())
        return 2;
      std::unique_ptr<km_dispenser_fixture, decltype (&km_dispenser_fixture_destroy)>
          fixture (km_dispenser_fixture_create (store, lane, device), km_dispenser_fixture_destroy);
      const km_hw_dispense_job intent { store, lane, device, job, 1 };
      if (!fixture || km_dispenser_fixture_authorize (fixture.get (), &intent, 1) != KM_HW_OK
          || km_dispenser_fixture_set_mode (fixture.get (), behavior) != KM_HW_OK)
        return 1;
      km_dispenser_fixture_set_connected (fixture.get (), mode != "offline");
      const auto adapter = km_dispenser_fixture_adapter (fixture.get ());
      result = km_hw_dispense (&adapter, &intent);
    }
  else
    return 2;
  std::cout << result.status << ' ' << result.confirmed << '\n';
  return std::cout ? 0 : 1;
}
