module "hosts" {
  source   = "../modules/host"
  for_each = { "a.example" = ["web"] }

  name = each.key
  tags = each.value
}

resource "terraform_data" "worker" {
  count = 3
  input = count.index
}
