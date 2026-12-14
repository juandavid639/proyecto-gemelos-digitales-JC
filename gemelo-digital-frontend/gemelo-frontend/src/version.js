// Versión visible de la app (formato AAAA.M.D). Se toma de package.json para
// que haya un solo lugar que actualizar en cada entrega.
import pkg from "../package.json";

export const APP_VERSION = pkg.version;
