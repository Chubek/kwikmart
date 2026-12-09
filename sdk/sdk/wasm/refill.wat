(module
  ;; Pure UI suggestion: min(max(target - on_shelf, 0), backroom).
  ;; This is not a ledger operation. -1 indicates invalid negative input.
  (func (export "refill") (param $shelf i32) (param $target i32) (param $back i32) (result i32)
    (local $needed i32)
    (if (i32.or (i32.lt_s (local.get $shelf) (i32.const 0))
                (i32.or (i32.lt_s (local.get $target) (i32.const 0))
                        (i32.lt_s (local.get $back) (i32.const 0))))
      (then (return (i32.const -1))))
    (if (i32.ge_s (local.get $shelf) (local.get $target))
      (then (return (i32.const 0))))
    (local.set $needed (i32.sub (local.get $target) (local.get $shelf)))
    (select (local.get $needed) (local.get $back)
            (i32.lt_s (local.get $needed) (local.get $back)))))
