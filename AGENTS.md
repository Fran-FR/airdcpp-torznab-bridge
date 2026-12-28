# Instrucciones para agentes

- **Leer `docs/es/FORK.md` antes de cambiar nada, y actualizarlo en la misma PR.** Dice qué rama es la buena, qué cambia respecto al original, qué reglas no se rompen, cómo se prueba y publica, y los fallos conocidos.
- Trabajar desde `homelab-v2.2`, no desde `master`. Las PR van contra `homelab-v2.2` de este fork (`gh` propone el original por defecto: usar `-R Fran-FR/airdcpp-torznab-bridge`).
- Repositorio público: nada de equipos, rutas, direcciones ni credenciales de la instalación donde se usa.
- Una variable nueva va a `app/config.py`, `.env.example` y la tabla del README; lo comprueba `tests/test_docs.py`.
- Publicar una imagen no la despliega. El despliegue lo hace quien lleva la instalación, con su propia documentación, que también hay que actualizar.
