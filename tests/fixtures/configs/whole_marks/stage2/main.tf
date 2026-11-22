# A sensitive output holding a whole server map keyed by the for_each keys,
# as a servers config's server_configs output does. Its leaves are host
# names, users and sizes, not secrets, and must not mask the same names
# elsewhere: an output masked whole collects only scalars.
locals {
  servers = {
    "a.example" = { user = "admin", size = "g6-standard-2" }
    "b.example" = { user = "deploy", size = "g6-nanode-1" }
  }
}

# The secret, a scalar.
variable "password" {
  sensitive = true
  default   = "SENSITIVE-CANARY-10"
}

module "hosts" {
  source   = "../modules/host"
  for_each = local.servers

  host     = each.key
  password = var.password
}

# The users and sizes again, unmarked, as resources that use them hold
# them, and the password copied unmarked inside a longer string.
resource "terraform_data" "accounts" {
  input = {
    authorized_users = ["admin", "deploy"]
    sizes            = ["g6-standard-2", "g6-nanode-1"]
    login            = nonsensitive("ssh admin@a.example # ${var.password}")
  }
}

output "server_configs" {
  value     = local.servers
  sensitive = true
}
