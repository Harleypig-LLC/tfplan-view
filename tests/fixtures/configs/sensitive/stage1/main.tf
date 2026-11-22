# Top level: the whole attribute is sensitive.
resource "terraform_data" "top" {
  input = var.canary_top
}

# Inside a map: only the one key is sensitive.
resource "terraform_data" "in_map" {
  input = {
    plain  = "visible-map-value"
    secret = var.canary_map
  }
}

# Inside a list of objects: one field of one element is sensitive.
resource "terraform_data" "in_list" {
  input = [
    {
      name  = "first"
      token = var.canary_list
    },
    {
      name  = "second"
      token = "visible-list-value"
    },
  ]
}

# Destroyed in stage2, so its canary appears in `before` only.
resource "terraform_data" "destroyed" {
  input = var.canary_destroyed
}

output "secret_out" {
  value     = var.canary_top
  sensitive = true
}
