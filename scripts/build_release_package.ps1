param(
    [string]$OutputDirectory,
    [switch]$MetadataOnly
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$version = (Get-Content -Raw -LiteralPath (Join-Path $root 'VERSION')).Trim()
if ($version -notmatch '^\d+\.\d+\.\d+$') { throw 'VERSION must be a semantic release number' }
$commit = (git -C $root rev-parse HEAD).Trim()
if ($LASTEXITCODE -ne 0 -or $commit -notmatch '^[0-9a-f]{40}$') { throw 'Cannot resolve Git commit' }

if (-not $OutputDirectory) { $OutputDirectory = Join-Path (Join-Path $root 'release-packages') "deploy-$version-$($commit.Substring(0, 7))" }
$target = [System.IO.Path]::GetFullPath($OutputDirectory)
if (Test-Path -LiteralPath $target) { throw "Output directory already exists: $target" }
New-Item -ItemType Directory -Path $target | Out-Null

if (-not $MetadataOnly) {
    $archive = Join-Path $target 'source.tar'
    git -C $root archive --format=tar --output=$archive HEAD -- VERSION backend/app backend/alembic backend/alembic.ini backend/requirements.txt frontend/index.html frontend/package.json frontend/package-lock.json frontend/vite.config.js frontend/public frontend/src
    if ($LASTEXITCODE -ne 0) { throw 'Git archive failed; commit the release source before packaging' }
    tar -xf $archive -C $target
    if ($LASTEXITCODE -ne 0) { throw 'Archive extraction failed' }
    Remove-Item -LiteralPath $archive
    $packagedVersion = (Get-Content -Raw -LiteralPath (Join-Path $target 'VERSION')).Trim()
    if ($packagedVersion -ne $version) { throw 'Working VERSION differs from committed release source' }

    $templates = @(
        @('.env.example', '.env.example'),
        @('README.md', 'README.md'),
        @('docker-compose.yml', 'docker-compose.yml'),
        @('backend/Dockerfile', 'backend/Dockerfile'),
        @('backend/.dockerignore', 'backend/.dockerignore'),
        @('frontend/Dockerfile', 'frontend/Dockerfile'),
        @('frontend/.dockerignore', 'frontend/.dockerignore'),
        @('frontend/nginx.conf', 'frontend/nginx.conf')
    )
    foreach ($template in $templates) {
        $source = Join-Path (Join-Path $root 'deployment') $template[0]
        if (-not (Test-Path -LiteralPath $source)) { throw "Missing deployment template: $source" }
        Copy-Item -LiteralPath $source -Destination (Join-Path $target $template[1])
    }
    New-Item -ItemType Directory -Path (Join-Path $target 'db') | Out-Null

    $readmePath = Join-Path $target 'README.md'
    $readme = [System.IO.File]::ReadAllText($readmePath)
    $marker = '{{RELEASE_PACKAGE}}'
    if (-not $readme.Contains($marker)) { throw 'Release README package marker missing' }
    $packageName = (Split-Path $target -Leaf) + '.tar.gz'
    [System.IO.File]::WriteAllText($readmePath, $readme.Replace($marker, $packageName))

    $templateStatus = @(git -C $root status --porcelain -- deployment scripts/build_release_package.ps1)
    if ($templateStatus.Count) { Write-Warning 'Packaging uncommitted deployment templates; commit them before a production release' }
}

Set-Content -LiteralPath (Join-Path $target 'release.env') -Encoding ascii -Value @("APP_VERSION=$version", "GIT_COMMIT=$commit")

if (-not $MetadataOnly) {
    $package = "$target.tar.gz"
    tar -czf $package -C $target .
    if ($LASTEXITCODE -ne 0) { throw 'Release archive creation failed' }
    Write-Output $package
} else {
    Write-Output (Join-Path $target 'release.env')
}
