// The makers' public addresses, shown on every Loam in Settings › Account
// (From the makers). Kept in this one file so nothing else in Loam names them.
export const MAKERS_SITE = 'https://myloam.space/'
export const MAKERS_EMAIL = 'hello@myloam.space'
export const makersSiteName = () => new URL(MAKERS_SITE).host
