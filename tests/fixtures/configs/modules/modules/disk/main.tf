variable "size" {
  type = number
}

resource "terraform_data" "disk" {
  count = 2
  input = { index = count.index, size = var.size }
}
