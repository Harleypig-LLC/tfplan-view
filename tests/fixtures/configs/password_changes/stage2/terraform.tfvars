# Sentinels, not secrets: a test asserts none of them reaches output.
users = {
  none = [
    { name = "a.example", password = "SENSITIVE-CANARY-20-none-old" },
    { name = "b.renamed", password = "SENSITIVE-CANARY-21-none-old" },
    { name = "c.example", password = "SENSITIVE-CANARY-22-none-old" },
  ]
  one = [
    { name = "a.example", password = "SENSITIVE-CANARY-20-one-new" },
    { name = "b.example", password = "SENSITIVE-CANARY-21-one-old" },
    { name = "c.example", password = "SENSITIVE-CANARY-22-one-old" },
  ]
  multiple = [
    { name = "a.example", password = "SENSITIVE-CANARY-20-multiple-new" },
    { name = "b.example", password = "SENSITIVE-CANARY-21-multiple-new" },
    { name = "c.example", password = "SENSITIVE-CANARY-22-multiple-old" },
  ]
  all = [
    { name = "a.example", password = "SENSITIVE-CANARY-20-all-new" },
    { name = "b.example", password = "SENSITIVE-CANARY-21-all-new" },
    { name = "c.example", password = "SENSITIVE-CANARY-22-all-new" },
  ]
}
