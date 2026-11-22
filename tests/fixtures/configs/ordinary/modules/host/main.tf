variable "host" {
  type = string
}

variable "settings" {
  type      = any
  sensitive = true
}

resource "terraform_data" "data" {
  input = {
    host     = var.host
    settings = var.settings
  }
}

output "label" {
  value = var.host
}
