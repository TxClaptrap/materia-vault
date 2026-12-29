# Política de versionado

Todos los proyectos usan [SemVer](https://semver.org/lang/es/) `MAJOR.MINOR.PATCH`:

- **PATCH** (`1.0.0 → 1.0.1`): hotfix, corrección de bug, parche de seguridad
  o cambio interno que no añade funcionalidad ni rompe compatibilidad.
- **MINOR** (`1.0.0 → 1.1.0`): nueva funcionalidad o configuración
  retrocompatible.
- **MAJOR** (`1.0.0 → 2.0.0`): cambio incompatible (estructura de configuración,
  permisos, interfaces de scripts o formato de datos).

## Reglas

1. La versión actual vive en el fichero `VERSION` (una línea, sin `v`).
2. Los cambios se acumulan en `CHANGELOG.md` bajo `## [Unreleased]` con
   secciones `Added`, `Changed`, `Fixed`, `Security` o `Removed`.
3. **No** se sube versión en cada commit. Se elige la versión al publicar un
   release, cuando el conjunto de cambios lo merece.
4. Antes de publicar:
   - Pasar `[Unreleased]` a `## [X.Y.Z] - AAAA-MM-DD` y actualizar `VERSION`.
   - Commit de release (`Release vX.Y.Z`).
   - Tag anotado: `git tag -a vX.Y.Z -m "vX.Y.Z"` y `git push origin main --tags`.
   - GitHub Release: `gh release create vX.Y.Z --title "vX.Y.Z" --notes-file <notas>`.
5. Un **hotfix** posterior a un release se documenta en una entrada nueva
   (`## [X.Y.(Z+1)]`) con sección `Fixed` o `Security`; no se reescribe la
   entrada del release anterior.
6. Si un cambio se queda sin publicar, permanece en `[Unreleased]` hasta el
   siguiente release.

## Ejemplo de hotfix

```text
1.0.0  → release inicial
1.0.1  → hotfix: corrige el filtrado de logs del bot
1.1.0  → nueva función: recordatorio semanal configurable
2.0.0  → cambio incompatible en el formato de memoria de proyectos
```

## Comandos útiles

```bash
# Ver estado y último tag
git describe --tags --always
git log --oneline -5

# Publicar release ya preparado en CHANGELOG
git tag -a v1.0.1 -m "v1.0.1"
git push origin main --tags
gh release create v1.0.1 --title "v1.0.1" --notes-file docs/releases/v1.0.1.md
```
