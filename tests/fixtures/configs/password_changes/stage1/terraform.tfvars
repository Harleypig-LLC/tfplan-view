# Sentinels, not secrets: a test asserts none of them reaches output.
users = {
  none = [
    { name = "a.example", password = "SENSITIVE-CANARY-20-none-old" },
    { name = "b.example", password = "SENSITIVE-CANARY-21-none-old" },
    { name = "c.example", password = "SENSITIVE-CANARY-22-none-old" },
  ]
  one = [
    { name = "a.example", password = "SENSITIVE-CANARY-20-one-old" },
    { name = "b.example", password = "SENSITIVE-CANARY-21-one-old" },
    { name = "c.example", password = "SENSITIVE-CANARY-22-one-old" },
  ]
  multiple = [
    { name = "a.example", password = "SENSITIVE-CANARY-20-multiple-old" },
    { name = "b.example", password = "SENSITIVE-CANARY-21-multiple-old" },
    { name = "c.example", password = "SENSITIVE-CANARY-22-multiple-old" },
  ]
  all = [
    { name = "a.example", password = "SENSITIVE-CANARY-20-all-old" },
    { name = "b.example", password = "SENSITIVE-CANARY-21-all-old" },
    { name = "c.example", password = "SENSITIVE-CANARY-22-all-old" },
  ]
}
