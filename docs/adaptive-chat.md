# Chat adaptativo de JARVIS

Desactivado de fábrica. Para probarlo en un servicio de ensayo con el motor
cloud de OpenAI y el agente orchestrator en modo function_calling, configura
OPENJARVIS_ADAPTIVE_MODELS=1. Usa una versión del SDK con Responses y soporte
para reasoning.encrypted_content. Verifica acceso a ambos modelos y permisos
Request para Chat Completions y Responses en el proyecto de OpenAI. Conserva
los permisos de audio y las claves del servidor. No incluyas claves en el chat.

El enrutamiento se aplica al propietario verificado cuando el chat usa el
agente del servidor. Mantén seleccionado gpt-4o-mini como alias de transición
o gpt-6-luna. Las integraciones, los clientes que aportan herramientas y
otros modelos quedan fuera del enrutamiento automático. Esto no migra otros
usos del modelo anterior, como procesos independientes del chat.

- Luna responde consultas normales con reasoning_effort=none, sin temperatura.
- Sol recibe niveles complex y very_complex y algunos análisis financieros
  o de contratos en español e inglés. Usa Responses, esfuerzo bajo y store=false.
- Al inicio de una pregunta usa /sol, /luna, modo Sol o modo Luna para elegir
  por un turno. El comando queda en el texto. Escribe autorizaciones por separado.
- El modelo propone llamadas. Las ejecuta el agente con sus permisos habituales.
  No hay reintento automático con otro modelo si falla una herramienta o el proveedor.
- El pie del chat muestra el modelo y una estimación con los tokens de entrada
  y salida que reporta el agente, a tarifa estándar sin descuentos por caché.
  No contabiliza audio, servicios externos, llamadas fallidas ni posibles
  continuaciones que el agente omita. No es una factura ni un límite de gasto.

## Pruebas antes de producción

1. Comprobar el modelo y los tokens en el pie tras un saludo y una consulta
   de punto de equilibrio. Comparar el tiempo hasta la primera respuesta.
2. Guardar un color ficticio con Luna y recuperarlo con /sol en otro chat.
   Confirmar el resultado de la herramienta y eliminar el dato de prueba.
3. En un entorno simulado, pedir una acción sensible y verificar que queda
   pendiente hasta recibir autorización escrita. Probar una clave sin Responses.
4. Comprobar dos turnos de voz en iPhone y lectura manual. Probar ambos modos.
5. Para revertir, desactivar la variable y seleccionar un modelo anterior
   aún disponible. Ningún cambio de esquema o migración de memoria.

Referencia: https://developers.openai.com/api/docs/guides/deployment-checklist
