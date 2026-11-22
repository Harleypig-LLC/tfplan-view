# A sensitive object holding ordinary values, each equal to or inside an
# identifier or an instance key elsewhere in this plan. None of them may
# mask what it matches.
variable "settings" {
  sensitive = true
  default = {
    kind   = "terraform_data" # every resource type here
    name   = "data"           # the resource name in every module
    call   = "modules"        # the module call, and an output
    output = "hosts"          # an output name
    attr   = "input"          # an attribute name
    domain = "example"        # inside every instance key
  }
}

# The secret, a scalar: only a scalar under a mark is collected by value.
variable "token" {
  sensitive = true
  default   = "SENSITIVE-CANARY-9"
}

module "modules" {
  source   = "../modules/host"
  for_each = toset(["a.example", "b.example"])

  host     = each.key
  settings = var.settings
}

# An unmarked copy of the canary inside a longer string, which only the
# substring rule masks, beside a plain string made of the ordinary values.
resource "terraform_data" "copy" {
  input = {
    url   = nonsensitive("https://u:${var.token}@a.example/")
    plain = "terraform_data-modules-example"
  }
}

output "hosts" {
  value = { for key, host in module.modules : key => host.label }
}

output "modules" {
  value = sort(keys(module.modules))
}
