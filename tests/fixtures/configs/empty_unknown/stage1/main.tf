resource "terraform_data" "becomes_unknown" {
  input = "known-before"
}

resource "terraform_data" "empties_updated" {
  input = {
    empty_string = ""
    empty_list   = []
    empty_map    = {}
    known        = "v1"
  }
}
