# Elements named by their label (#39, #41).
resource "terraform_data" "firewall" {
  input = {
    inbound = [
      { label = "ssh", ports = "22" },
      { label = "http", ports = "80" },
    ]
  }
}

# A module called with count, holding one labelled resource: the shape
# that differs from a resource's own count.
locals {
  boots = ["boot-a"]
}

module "boot_disk" {
  source = "../modules/boot"
  count  = length(local.boots)

  label = local.boots[count.index]
  size  = 10
}

# Labels masked on both sides; the elements pair by name.
resource "terraform_data" "vault_rules" {
  input = [
    { name = "a", label = sensitive("SENSITIVE-CANARY-30"), ports = "8200" },
    { name = "b", label = sensitive("SENSITIVE-CANARY-31"), ports = "8201" },
    { name = "c", label = sensitive("SENSITIVE-CANARY-32"), ports = "8202" },
  ]
}
