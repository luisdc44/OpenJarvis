# Microsoft Graph en OpenJarvis

Primera fase opcional para el propietario del servidor web. En **Data Sources →
Microsoft · Solo lectura**, vincula una cuenta a la vez. Elige una cuenta personal
o profesional en Microsoft. Consulta los diez correos más recientes de la bandeja
de entrada (asunto, remitente, fecha y estado de lectura), hasta diez citas del
calendario principal en los próximos siete días o hasta veinte elementos de la
raíz de OneDrive. Las horas se presentan en la zona del navegador.

Estas vistas no descargan cuerpos, archivos ni adjuntos. No se sincronizan con la
memoria, el historial ni los modelos de chat. No hay herramientas para agentes, envíos,
ediciones ni acceso específico a buzones compartidos. El conector anterior de
Outlook por IMAP es independiente.

## Consultas desde el chat web

Escribe un comando en el chat o usa una de estas frases en conversación continua.
Abre cada cuenta para ver el detalle de la consulta.

| Comando | Ejemplo por voz |
|---|---|
| `/microsoft` | Jarvis, dame mi resumen de Microsoft. |
| `/microsoft correo` | Jarvis, revisa mis correos de Outlook. |
| `/microsoft agenda` | Jarvis, consulta mi agenda de Microsoft. |
| `/microsoft archivos` | Jarvis, lista mis archivos de OneDrive. |

El resumen reúne correo y agenda. Las consultas cubren todas las cuentas
vinculadas y respetan los límites de cada vista por cuenta. El número de correos
sin leer corresponde solo a los mensajes revisados. Una cita compartida entre
dos calendarios puede contarse dos veces. Para consultar una sola cuenta, abre
**Data Sources**. Un fallo se indica como dato no disponible.

El navegador reconoce comandos completos. Usa los comandos escritos para
evitar ambigüedad. Otras frases se procesan como chat normal y el modelo no
puede consultar estas vistas ni responder preguntas sobre el resultado anterior.
La vista se borra al cerrarla, ocultar la pestaña, cambiar de conversación o
enviar el siguiente mensaje. En conversación continua, el servicio de
transcripción recibe tu audio como de costumbre. El sintetizador recibe solo
cantidades y avisos fijos. Los asuntos, remitentes, nombres de archivo y
etiquetas de las cuentas se muestran en pantalla y quedan fuera de la síntesis.

## Configuración del servidor

Usa un solo proceso y un solo disco persistente. La interfaz web y la API deben
compartir el mismo origen HTTPS. Instala los extras server y security-signing
(incluidos en la imagen Docker). Usa una clave de propietario y mantén la clave de
integraciones separada. Quien tenga la clave de propietario podrá ver estas
consultas. Protege también el acceso al entorno del servidor y a sus copias.

1. Registra una aplicación Web con cuentas organizativas y personales. Usa la
   URI exacta del servidor seguida de
   `/v1/connectors/microsoft/oauth/callback`. Deja desmarcados los flujos
   implícitos e híbridos.
2. Configura permisos delegados User.Read, Mail.Read, Calendars.Read y Files.Read.
   Mail.Read y Files.Read permiten más lectura que las vistas de este panel.
   Al conectar se solicita también offline_access para poder renovar el acceso.
   Revisa las políticas de cada organización antes de aceptar. No se necesita
   otorgar a la aplicación acceso sin usuario a todos los buzones.
3. Configura los valores en el entorno privado del servidor. No incluyas secretos
   en el repositorio, en la interfaz del navegador, en capturas ni en los logs.

| Variable | Valor |
|---|---|
| OPENJARVIS_HOME | Directorio persistente existente |
| OPENJARVIS_API_KEY | Clave privada de propietario existente |
| OPENJARVIS_MICROSOFT_ORIGIN | Origen público HTTPS, sin ruta ni barra final |
| OPENJARVIS_MICROSOFT_CLIENT_ID | Identificador de aplicación de Entra |
| OPENJARVIS_MICROSOFT_CLIENT_SECRET | Valor del secreto de cliente, con fecha de renovación controlada |
| OPENJARVIS_MICROSOFT_CACHE_KEY | Clave Fernet independiente y estable, de 32 bytes codificados en base64 URL-safe |
| OPENJARVIS_MICROSOFT_ENABLED | 1 para activar tras completar los pasos anteriores |

Genera la clave de cifrado en un entorno privado con
`python -c "import secrets,base64; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"`.
Conserva su valor en el gestor de secretos. Si se pierde, habrá que volver a
autorizar las cuentas. Rota el secreto del cliente por separado.

## Comprobación y revocación

Prueba primero una cuenta de ensayo. Verifica el dominio de Microsoft y los
permisos pedidos. Vuelve a Data Sources y comprueba los tres apartados. Repite
con otra cuenta y verifica que los resultados cambien. Tras reiniciar el proceso,
comprueba que ambas conexiones se conservan. No registres los cuerpos HTTP, las
cookies ni los encabezados de autorización en el proxy o el servidor.

La devolución OAuth usa POST, PKCE S256 y una operación de un solo uso ligada
al navegador mediante una cookie HTTPS HttpOnly de diez minutos. Si reinicias
durante el inicio de sesión o abres otro flujo en el mismo navegador, vuelve a
empezar. Los tokens de acceso se usan en memoria. Los de renovación y los
identificadores se cifran en `$OPENJARVIS_HOME/data/microsoft/accounts.enc`.

**Desconectar** elimina la autorización almacenada localmente. Para retirar
el consentimiento en origen usa la administración de aplicaciones de la cuenta
Microsoft correspondiente. Para detener el módulo completo, desactiva
OPENJARVIS_MICROSOFT_ENABLED y reinicia. Esto conserva el archivo cifrado.
