variable "name" {
  type = string
}

variable "tags" {
  type = list(string)
}

resource "terraform_data" "instance" {
  input = { name = var.name, tags = var.tags }
}

resource "terraform_data" "boot_disk" {
  input = "${var.name}-boot"
}

resource "terraform_data" "firewall" {
  input = "${var.name}-fw"
}

module "disks" {
  source = "../disk"
  size   = 10
}
