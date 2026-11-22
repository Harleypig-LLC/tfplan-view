# No stage2: generate plans this same config against its own state.
resource "terraform_data" "steady" {
  input = "unchanged"
}
