resource "terraform_data" "top" {
  input = var.canary_top
}

resource "terraform_data" "in_map" {
  input = {
    plain  = "visible-map-value"
    secret = var.canary_map
  }
}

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

# Created, so its canary appears in `after` only.
resource "terraform_data" "created" {
  input = {
    nested = {
      deeper = [var.canary_created]
    }
  }
}

output "secret_out" {
  value     = var.canary_top
  sensitive = true
}
