# Require one image report tied to the local Docker config digest.
if length != 1 then error("Expected one scan report") else .[0] end |
if (($image | test("^sha256:[a-f0-9]{64}\\z")) and
    .Metadata.ImageID == $image and .ArtifactType == "container_image")
then . else error("Unexpected scan identity") end |
if (.Results | type != "array" or length == 0)
then error("Missing scan results") else . end |
[.Results[] |
  if (.Target | type != "string" or length == 0) then error("Missing target") else . end |
  .Target as $target |
  if .Vulnerabilities == null then empty
  elif (.Vulnerabilities | type != "array") then error("Invalid vulnerabilities")
  else .Vulnerabilities[] end |
  if (.Severity | IN("UNKNOWN","LOW","MEDIUM","HIGH","CRITICAL") | not)
  then error("Invalid severity") else . end |
  select(.Severity == "CRITICAL" or (.Severity == "HIGH" and
      ((.FixedVersion // "") | length > 0))) | . + {ScanTarget: $target}] |
.[], (length == 0)
