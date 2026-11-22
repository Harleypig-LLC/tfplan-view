# a.example: its instance's tags change (update). b.example: new (create).
module "hosts" {
  source = "../modules/host"
  for_each = {
    "a.example" = ["web", "db"]
    "b.example" = ["web"]
  }

  name = each.key
  tags = each.value
}

# count 3 -> 2: worker[2] is destroyed.
resource "terraform_data" "worker" {
  count = 2
  input = count.index
}
