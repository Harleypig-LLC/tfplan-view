variable "host" {
  type = string
}

variable "password" {
  type      = string
  sensitive = true
}

resource "terraform_data" "this" {
  input = {
    label    = var.host
    user     = "admin"
    password = var.password
  }
}
