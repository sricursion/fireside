# Package the Lambda code with Linux arm64 wheels, then deploy with SAM.
# Everything it creates is deleted at -ExpiryAt (Asia/Kolkata) by the stack's own schedule.
param(
  [string]$Profile = "winter",
  [string]$Region = "ap-south-1",
  [string]$ExpiryAt = "2026-12-27T20:00:00"
)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$sam = Join-Path $PSScriptRoot ".venv\Scripts\sam.exe"
$py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
function Invoke-Aws { & $py -m awscli @args }

$account = Invoke-Aws sts get-caller-identity --profile $Profile --query Account --output text
$artifacts = "fireside-artifacts-$account"

# Our own deploy bucket (not SAM's shared one), with a backstop expiry on every object.
$ErrorActionPreference = "Continue"   # a missing bucket makes head-bucket write to stderr; that's expected
$existing = Invoke-Aws s3api list-buckets --profile $Profile --query "Buckets[?Name=='$artifacts'].Name" --output text
$ErrorActionPreference = "Stop"
if (-not $existing) {
  Invoke-Aws s3api create-bucket --bucket $artifacts --region $Region --profile $Profile `
    --create-bucket-configuration "LocationConstraint=$Region" | Out-Null
  Invoke-Aws s3api put-public-access-block --bucket $artifacts --profile $Profile `
    --public-access-block-configuration "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true"
}
$lifecycle = '{"Rules":[{"ID":"results-day-backstop","Status":"Enabled","Filter":{"Prefix":""},"Expiration":{"Date":"2026-12-28T00:00:00Z"}}]}'
$lifecycle | Out-File -Encoding ascii "$env:TEMP\fireside-lifecycle.json"
Invoke-Aws s3api put-bucket-lifecycle-configuration --bucket $artifacts --profile $Profile `
  --lifecycle-configuration "file://$env:TEMP\fireside-lifecycle.json"

# Amazon Transcribe custom vocabulary for Tamil festival words (deleted by the cleanup on expiry).
$ErrorActionPreference = "Continue"
& $py scripts\create_vocabulary.py $Profile $Region
$ErrorActionPreference = "Stop"

# Package: our code plus Linux arm64 wheels for the streaming SDK (no Docker needed).
$build = Join-Path $PSScriptRoot ".build"
if (Test-Path $build) { Remove-Item -Recurse -Force $build }
New-Item -ItemType Directory $build | Out-Null
Copy-Item src\*.py, src\index.html $build
$ErrorActionPreference = "Continue"
& (Join-Path $PSScriptRoot ".venv\Scripts\python.exe") -m pip install -q --target $build `
  --platform manylinux2014_aarch64 --implementation cp --python-version 3.12 --only-binary=:all: `
  -r src\requirements.txt
if ($LASTEXITCODE -ne 0) { throw "packaging failed" }

$ErrorActionPreference = "Continue"   # sam prints progress on stderr
& $sam deploy --template-file template.yaml --stack-name fireside --s3-bucket $artifacts --s3-prefix fireside `
  --capabilities CAPABILITY_IAM --region $Region --profile $Profile `
  --parameter-overrides "ArtifactsBucket=$artifacts" "ExpiryAt=$ExpiryAt" `
  --no-confirm-changeset --no-fail-on-empty-changeset
if ($LASTEXITCODE -ne 0) { throw "sam deploy failed" }
$ErrorActionPreference = "Stop"
Invoke-Aws cloudformation describe-stacks --stack-name fireside --region $Region --profile $Profile `
  --query "Stacks[0].Outputs[].[OutputKey,OutputValue]" --output text
