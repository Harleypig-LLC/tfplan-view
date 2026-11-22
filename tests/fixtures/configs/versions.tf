# Copied into every stage's root by ../generate, so all cases plan against
# the same provider versions. Exact pins: a floating constraint would let a
# provider release change the fixtures on regeneration.
terraform {
  required_providers {
    random = {
      source  = "hashicorp/random"
      version = "3.9.1"
    }
    local = {
      source  = "hashicorp/local"
      version = "2.9.1"
    }
  }
}
