# Applied first, so stage2 can stop managing it without destroying it.
resource "terraform_data" "forgotten" {
  input = "left-in-place"
}
