# A list of users whose passwords alone are sensitive. Each side carries
# its own marks, and only the password paths are marked on either.
variable "users" {
  type = list(object({ name = string, password = string }))
}

resource "terraform_data" "db_users" {
  input = [for u in var.users : { name = u.name, password = sensitive(u.password) }]
}
