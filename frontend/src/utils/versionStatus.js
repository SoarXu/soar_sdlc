export function releaseStatus(frontendVersion, backend) {
  const frontend = frontendVersion?.trim()
  const server = backend?.app_version?.trim()
  if (!frontend || !server) return '版本信息无法获取'
  return frontend === server ? '一致' : '版本不一致'
}
