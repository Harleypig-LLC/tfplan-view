# Created this plan, so every attribute it exports is unknown until apply.
resource "random_id" "pending" {
  byte_length = 4
}

# Create: known, empty and unknown values side by side.
resource "terraform_data" "created" {
  input = {
    empty_string = ""
    empty_list   = []
    empty_map    = {}
    known        = "visible"
    unknown      = random_id.pending.hex
    nested = {
      empty_list = []
      unknown    = random_id.pending.id
    }
  }
}

# Update: a known value becomes unknown.
resource "terraform_data" "becomes_unknown" {
  input = random_id.pending.hex
}

# Update: empty values kept, one known value changes.
resource "terraform_data" "empties_updated" {
  input = {
    empty_string = ""
    empty_list   = []
    empty_map    = {}
    known        = "v2"
  }
}

resource "local_file" "empty_content" {
  filename = "./empty.txt"
  content  = ""
}

output "unknown_out" {
  value = random_id.pending.hex
}

output "empty_out" {
  value = []
}
