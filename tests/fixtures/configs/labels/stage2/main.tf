# Elements named by their label (#39, #41). http is relabelled https,
# and mariadb is added.
resource "terraform_data" "firewall" {
  input = {
    inbound = [
      { label = "ssh", ports = "22" },
      { label = "https", ports = "80" },
      { label = "mariadb", ports = "3306" },
    ]
  }
}

# A module called with count, holding one labelled resource: [0] changes
# size (update), [1] is new (create).
#
# ICEBOX: 2026-11-22 — the count instance cannot be named by its label in
# a generated fixture: the tree reads a top-level resource `label`, and no
# pinned provider (terraform_data, random, local) has one, so the label sits
# under `input`. Keywords: module count label fixture, count instance label,
# labelled module count, top-level label attribute, credential-free provider
# with label. Revisit with a credential-free provider whose resource has a
# top-level `label`.
locals {
  boots = ["boot-a", "boot-b"]
}

module "boot_disk" {
  source = "../modules/boot"
  count  = length(local.boots)

  label = local.boots[count.index]
  size  = 20
}

# Labels masked on both sides; the elements pair by name. a is unchanged,
# b keeps its label and changes its ports, and c's label changes.
resource "terraform_data" "vault_rules" {
  input = [
    { name = "a", label = sensitive("SENSITIVE-CANARY-30"), ports = "8200" },
    { name = "b", label = sensitive("SENSITIVE-CANARY-31"), ports = "8301" },
    { name = "c", label = sensitive("SENSITIVE-CANARY-33"), ports = "8202" },
  ]
}
