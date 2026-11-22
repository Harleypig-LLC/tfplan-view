variable "label" {
  type = string
}

variable "size" {
  type = number
}

resource "terraform_data" "this" {
  input = { label = var.label, size = var.size }
}
