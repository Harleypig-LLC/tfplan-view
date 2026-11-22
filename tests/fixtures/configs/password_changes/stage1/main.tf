# Four lists of three users each, sensitive passwords only. stage2 changes
# no password in `none` (a name changes instead), one in `one`, two in
# `multiple` and all three in `all`.
variable "users" {
  type = map(list(object({ name = string, password = string })))
}

resource "terraform_data" "users" {
  for_each = var.users

  input = [for u in each.value : { name = u.name, password = sensitive(u.password) }]
}
