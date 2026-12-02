$missingIds = @(
    docker exec sari-postgis-local psql `
        -U postgres -d sari_dev -At `
        -c "SELECT apt_cd FROM apt_complex WHERE status = 'no_jibun';"
)

$aptDir = "backend/data/raw/seoul-apt/2026-12-01"

$aptRows = @(
    Get-ChildItem $aptDir -Filter "*.json" -File |
        Where-Object { $_.Name -ne "manifest.json" } |
        ForEach-Object {
            (Get-Content $_.FullName -Raw -Encoding UTF8 |
                ConvertFrom-Json).OpenAptInfo.row
        }
)

$missingRows = @(
    $aptRows | Where-Object {
        $_.APT_CD -in $missingIds
    }
)

[PSCustomObject]@{
    RawRows = $aptRows.Count
    MissingJibunRows = $missingRows.Count
    HasRoadAddress = @(
        $missingRows | Where-Object {
            -not [string]::IsNullOrWhiteSpace($_.APT_RDN_ADDR)
        }
    ).Count
    HasRoadNameAndDetail = @(
        $missingRows | Where-Object {
            -not [string]::IsNullOrWhiteSpace($_.RDN_ADDR) -and
            -not [string]::IsNullOrWhiteSpace($_.ROAD_DADDR)
        }
    ).Count
    HasApprovalDate = @(
        $missingRows | Where-Object {
            -not [string]::IsNullOrWhiteSpace($_.USE_APRV_YMD)
        }
    ).Count
} | Format-List

$missingRows |
    Select-Object -First 10 `
        APT_CD, APT_NM, APT_RDN_ADDR, `
        RDN_ADDR, ROAD_DADDR, USE_APRV_YMD |
    Format-List
