"""Borradores de documentos legales globales en español para el servicio operado desde Corea.

Describen el mismo servicio que documents_en (versión base global en inglés). Son una
traducción de accesibilidad, no una afirmación de que un documento cumple todas las leyes locales.
Los anexos por mercado se publican con el mismo doc_key y una jurisdicción más específica.
"""

from __future__ import annotations

from datetime import date

from app.config import Settings
from app.legal.documents_v2 import LegalDocument

_MONTHS = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
)


def _company(settings: Settings) -> str:
    return (
        f"{settings.legal_company_name}, representada por "
        f"{settings.legal_representative_name} (la \"Empresa\")"
    )


def _seller(settings: Settings) -> str:
    values = (
        ("Razón social", settings.legal_company_name),
        ("Representante", settings.legal_representative_name),
        ("Número de registro comercial", settings.legal_business_registration_number),
        ("Registro de venta a distancia", settings.legal_mail_order_registration_number),
        ("Dirección", settings.public_business_address),
        ("Teléfono", settings.legal_phone),
        ("Atención al cliente", settings.legal_support_email),
    )
    rows = [f"- {label}: {value}" for label, value in values if value.strip()]
    if settings.commerce_missing_fields:
        rows.append(
            "- Actualmente no se ofrecen productos de pago. Los datos del vendedor exigidos "
            "por la ley se añadirán antes de que comiencen las ventas de pago en la web."
        )
    return "\n".join(rows)


def _ai_processors(settings: Settings) -> str:
    # La lista viene de LEGAL_AI_PROVIDERS, no de la configuración de llamadas del propio servicio.
    providers = set(settings.legal_ai_provider_names)

    rows: list[str] = []
    if "gemini" in providers:
        rows.append(
            "- Google LLC (Estados Unidos e instalaciones de procesamiento globales): entradas "
            "de conversación, contexto necesario, resultados de IA y señales de seguridad; "
            "generación de respuestas y revisión de seguridad, evaluación de conversaciones y "
            "respuestas sugeridas, selección de contenido y clasificación de emociones para la "
            "síntesis de voz; se transfieren a medida que se usa el servicio mediante canales "
            "cifrados; los datos de supervisión de abusos pueden conservarse hasta 55 días en el "
            "modo de API de pago y no se usan para mejorar los modelos de Google salvo que la "
            "Empresa lo autorice por separado."
        )
    if "grok" in providers:
        rows.append(
            "- SpaceXAI LLC (Estados Unidos): entradas de conversación, contexto necesario y "
            "resultados de IA; planificación de respuestas y revisión de seguridad; se transfieren "
            "a medida que se usa el servicio; se conservan hasta 30 días por defecto y no se usan "
            "para entrenar modelos sin permiso expreso."
        )
    if "openai" in providers:
        rows.append(
            "- OpenAI, L.L.C. (Estados Unidos): audio del micrófono, contexto de conversación "
            "necesario y texto de respuesta; transcripción, generación de respuestas o de voz y "
            "selección de contenido; se transfieren a medida que se usa el servicio mediante "
            "canales cifrados; la Empresa no conserva el audio del micrófono después de la "
            "transcripción, mientras que el proveedor puede conservar los registros de supervisión "
            "de abusos de la API hasta 30 días por defecto; los datos de la API no se usan para "
            "entrenar modelos salvo autorización por separado."
        )
    if "fish" in providers:
        if settings.fish_data_use_mode == "paid":
            rows.append(
                "- Hanabi AI Inc. (API de Fish Audio, plan de pago, Estados Unidos): texto de "
                "respuesta de IA; síntesis de voz de los personajes; se transfiere a medida que se "
                "usa el servicio mediante canales cifrados; las solicitudes de síntesis no se "
                "conservan en el plan de pago (contacto: support@fish.audio)."
            )
        else:
            rows.append(
                "- Hanabi AI Inc. (API de Fish Audio, modelo gratuito, Estados Unidos): texto de "
                "respuesta de IA; síntesis de voz de los personajes; se transfiere a medida que se "
                "usa el servicio mediante canales cifrados; se conserva durante el período que fijen "
                "las políticas de Fish Audio y puede usarse para mejorar los servicios y modelos de "
                "IA de Fish Audio; este modo no se usa en el servicio de producción "
                "(contacto: support@fish.audio)."
            )
    if "langfuse" in providers:
        rows.append(
            "- ClickHouse, Inc. (Langfuse Cloud, instalaciones de Amazon Web Services en la región "
            "de Tokio, Japón): entradas de conversación, contexto necesario y resultados de IA; "
            "registros de procesamiento usados para revisar la calidad de las respuestas de IA y "
            "diagnosticar fallos; se transfieren a medida que se usa el servicio mediante canales "
            "cifrados; se conservan hasta que la Empresa los elimine o termine el contrato, y se "
            "eliminan en el plazo de un mes tras el fin del contrato "
            "(contacto: privacy@clickhouse.com)."
        )
    if "solar" in providers:
        rows.append(
            "- Upstage Co., Ltd. (República de Corea): entradas de conversación, contexto necesario "
            "y resultados de IA; generación de respuestas y revisión de seguridad; se procesan a "
            "medida que se usa el servicio."
        )
    return "\n".join(rows) or "- Actualmente ninguna API de IA externa recibe datos de conversación."


def _date(value: date) -> str:
    return f"{value.day} de {_MONTHS[value.month - 1]} de {value.year}"



def build_spanish_documents(
    settings: Settings, effective_at: date
) -> tuple[LegalDocument, ...]:
    missing = settings.legal_missing_fields
    if missing:
        raise ValueError("Missing legal identity fields: " + ", ".join(missing))
    company = _company(settings)
    service = settings.service_display_name
    seller = _seller(settings)
    processors = _ai_processors(settings)
    effective = _date(effective_at)

    terms = f"""Términos del servicio de {service}

1. Objeto y operador
Estos Términos regulan el uso del servicio de conversación con personajes de IA {service} y de las funciones relacionadas que opera {company}.

2. Aviso sobre IA generativa
El Servicio usa IA generativa para conversaciones, audio, imágenes, video, recomendaciones y funciones de etapas de relación. Los personajes de IA son ficticios, y los resultados de la IA pueden ser inexactos, inapropiados o parecidos a los que se ofrecen a otras personas. El Servicio es de entretenimiento y no sustituye el asesoramiento médico, legal, psicológico, financiero ni de emergencia. Las puntuaciones de afinidad, las etapas de relación y los resultados de las confesiones son estados de juego dentro del servicio y no crean una relación, promesa ni derecho legal reales.

3. Requisitos y cuentas
Debes tener al menos 16 años para crear una cuenta. El contenido que legalmente requiere verificación de mayoría de edad solo está disponible después de que la Empresa confirme, mediante un método de verificación de identidad aprobado, que el usuario tiene al menos 19 años. Debes proporcionar información veraz, proteger tus credenciales de acceso y no transferir ni prestar tu cuenta.

4. Funcionamiento del servicio
La Empresa puede ofrecer chat con IA, llamadas de voz o de estilo videollamada, contenido multimedia de personajes, progresión de la relación, acciones especiales y funciones basadas en créditos. El mantenimiento, las interrupciones, los fallos de terceros, los requisitos de seguridad o los cambios operativos pueden interrumpir o modificar el Servicio. Los cambios importantes y la terminación se anunciarán con antelación cuando sea razonablemente posible. Como los resultados de la IA son probabilísticos, no se garantiza una respuesta, puntuación, etapa o desbloqueo concretos.

5. Uso aceptable
No debes robar cuentas ni medios de pago, automatizar ni aplicar ingeniería inversa al Servicio sin permiso, eludir controles de seguridad o de acceso, aprovechar errores, obtener o comerciar créditos de forma fraudulenta, ni crear o distribuir material ilegal o dañino, material sexual que involucre a menores, o contenido que infrinja la privacidad, los derechos de imagen, la propiedad intelectual u otros derechos. No envíes información de identificación, financiera, de salud, sexual, política ni datos personales de terceros que no sean necesarios. Si existe un riesgo inmediato de daño, contacta a los servicios de emergencia en lugar de a un personaje de IA.

6. Contenido y propiedad intelectual
Los personajes, el software, las imágenes, los videos, el audio y otros materiales que proporcionan la Empresa o sus licenciantes siguen siendo de su propiedad. Conservas los derechos que legítimamente tengas sobre tus entradas. Otorgas a la Empresa un permiso no exclusivo, durante el período y con el alcance necesarios para operar la función solicitada, para almacenar, transmitir, transformar y mostrar las entradas y los resultados. La Empresa no los usa para publicidad ni para entrenar modelos sin un permiso por separado. La Empresa puede revisar, bloquear o eliminar contenido cuando sea necesario por seguridad, por reclamaciones de derechos o para cumplir la ley.

7. Servicios de pago y créditos
El producto, el precio, la moneda, los créditos, las condiciones, el vencimiento y las restricciones al desistimiento se muestran antes de la compra. El pago lo procesa la tienda de aplicaciones o el proveedor de pagos correspondiente; la Empresa no almacena números de tarjeta completos ni contraseñas de tarjetas. Los créditos de pago vencen un año después de la fecha de pago, y los créditos de pago no usados se pierden después de ese período; este vencimiento se muestra antes de la compra y no se aplica a los créditos de pago comprados antes de que se mostrara en la pantalla de compra. La Empresa no ofrece pagos recurrentes (de renovación automática); cada pago es un pago único aprobado por el usuario. Los créditos promocionales pueden vencer según se indique, no tienen valor en efectivo y no se pueden transferir, prestar ni vender.

8. Cancelación y reembolsos
Se aplican las leyes de consumo obligatorias y el proceso del proveedor de pagos. Según la política de servicio coreana, el usuario puede, en general, desistir dentro de los siete días siguientes a la fecha más tardía entre la recepción de la información del contrato y el inicio del suministro, salvo cuando el suministro digital inmediato limite legalmente el desistimiento tras aviso y confirmación previos. Los créditos de pago no usados se reembolsan por completo. En el caso de créditos usados parcialmente, la parte usada puede descontarse según lo permita la ley. Un reembolso revierte los créditos suministrados por esa compra, incluidos los créditos de bono asociados. Las compras en la App Store siguen el proceso de reembolso de Apple; las demás solicitudes pueden enviarse a {settings.legal_support_email}.

9. Suspensión, objeciones y eliminación de la cuenta
La Empresa puede restringir el uso por infracciones legales, contractuales o de seguridad. Salvo en casos urgentes, indicará el motivo, la duración y el canal para presentar objeciones. Los usuarios pueden solicitar una revisión humana en {settings.legal_support_email}. La eliminación de la cuenta está disponible en Configuración. Los datos del servicio se eliminan tras la baja, excepto los registros que deban conservarse por ley.

10. Cambios en estos Términos
Los cambios generales se anuncian con al menos siete días de antelación, y los cambios sustancialmente desfavorables con al menos 30 días cuando se aplique la ley coreana. Los cambios que requieran consentimiento se presentarán para que des tu consentimiento expreso; el simple uso continuado no se considerará consentimiento cuando la ley exija una elección expresa.

11. Responsabilidad y disputas
La Empresa responde, según exija la ley aplicable, por los daños causados por su dolo o negligencia. La responsabilidad puede limitarse, en la medida permitida por la ley, ante hechos fuera de su control razonable. Estos Términos se rigen por las leyes de la República de Corea, sin privar al consumidor de las protecciones obligatorias del país donde reside. Las disputas se resuelven ante un tribunal competente según la ley aplicable.

12. Idioma
Esta versión en español se ofrece por accesibilidad. Si contradice la versión en coreano, prevalece la versión en coreano en la medida permitida por la legislación local obligatoria.

13. Información de la empresa
{seller}

Fecha de entrada en vigor: {effective}"""


    privacy = f"""Política de privacidad de {service}

{company} opera el servicio {service} y trata los datos personales como se describe a continuación.

1. Datos, finalidades y conservación
- Cuenta y autenticación: proveedor e identificador del inicio de sesión social, correo facilitado por el proveedor, apodo, fecha de nacimiento, género (opcional), idioma preferido, horas de registro e inicio de sesión y estado de la cuenta; se usan para el acceso a la cuenta, la verificación de edad y la localización; se conservan hasta la eliminación de la cuenta.
- Conversaciones con IA y contenido: texto o imágenes enviados, audio del micrófono, transcripción, resultados de la IA, personaje, marcas de tiempo de llamadas y turnos, interacciones, acciones especiales, afinidad, objetivos y resultados de las etapas; se usan para la transcripción, la selección de respuestas y contenido, la continuidad de la conversación y la progresión; la Empresa no almacena el audio original del micrófono después de la transcripción, mientras que las transcripciones y el historial de conversaciones y progresión se conservan hasta la eliminación de la cuenta.
- Comunidad y seguridad: seguimientos, me gusta, bloqueos, reportes, pruebas aportadas y registros de acceso; se usan para ofrecer funciones y atender abusos o reclamaciones de derechos; normalmente se conservan hasta su eliminación, y los registros de reportes y disputas se conservan tres años después de su resolución.
- Pagos y créditos: producto, importe, moneda, número de pedido, identificador de transacción del proveedor, descripción enmascarada del medio de pago, estado de aprobación, cancelación y reembolso, y registro de créditos; se usan para ejecutar el contrato, emitir recibos, procesar reembolsos y resolver disputas; los registros de contratos, pagos y suministro se conservan cinco años y los de reclamaciones tres años cuando se aplique la ley coreana.
- Verificación de identidad y de mayoría de edad: información de vinculación (CI), fecha de nacimiento, género, condición de nacionalidad, operador, hora y resultado de la verificación; se usan para comprobar la identidad, la edad, las cuentas duplicadas y el fraude; se conservan hasta la eliminación de la cuenta salvo que la ley exija un plazo mayor. La Empresa no almacena el número de registro de residente, el número completo de la tarjeta ni la contraseña de la cuenta social.
- Notificaciones, analítica y seguridad: token push, dispositivo, sistema operativo y versión de la app, identificadores de instalación o de analítica de Firebase, eventos de uso de funciones, identificador interno de miembro, datos de fallos y rendimiento, dirección IP, hora de acceso, estado de las respuestas y eventos de seguridad; se usan para notificaciones, analítica del producto, fiabilidad y prevención de abusos; la analítica se conserva hasta 14 meses, los registros de seguridad hasta un año, los datos de Crashlytics normalmente 90 días y los identificadores de instalación de FCM hasta 180 días después de solicitar su eliminación.
- Medición publicitaria: en Android, el identificador de publicidad (ID de publicidad de Google), los eventos de instalación, apertura, registro y compra dentro de la app con su importe y moneda, el dispositivo, el sistema operativo, la versión de la app y la IP; en la web, las páginas visitadas, las compras de créditos completadas y la información del navegador; se usan para medir instalaciones y conversiones de los anuncios de la Empresa y optimizar su entrega; la Empresa no los conserva por separado y Meta los conserva según su política de datos.

2. Bases legales y origen
Los datos se tratan para celebrar y ejecutar el contrato del servicio, cumplir obligaciones legales, proteger el Servicio y a los usuarios y, cuando sea necesario, con base en el consentimiento. El marketing solo se trata tras el consentimiento opcional. Los datos se obtienen del usuario, del proveedor de inicio de sesión social, del proveedor de pagos o de verificación de identidad y del uso de las apps, el sitio web y los servidores.

3. Proveedores de servicios y tratamiento internacional
La Empresa usa proveedores de alojamiento en la nube, autenticación, analítica, pagos, verificación de identidad e IA solo en la medida necesaria para operar el Servicio. El tratamiento actual por IA puede incluir:
{processors}
Los detalles como el destinatario, el país, la finalidad, los datos y el plazo de conservación se informan antes de cualquier consentimiento por separado que exija la ley coreana. Los proveedores y las transferencias internacionales pueden cambiar; los cambios importantes se reflejarán en esta Política antes de entrar en vigor.

4. Comunicación de datos
La Empresa no vende datos personales. Solo los comunica a otro responsable con consentimiento, cuando sea necesario para una transacción que solicite el usuario o cuando la ley lo permita o lo exija. Las pantallas de pago y de verificación de identidad pueden mostrar avisos y consentimientos adicionales específicos de cada destinatario.

5. Derechos y opciones
Los usuarios pueden solicitar el acceso, la rectificación, la supresión, la suspensión del tratamiento, la retirada del consentimiento opcional y la eliminación de la cuenta desde Configuración o en {settings.privacy_officer_email}. La Empresa verifica la identidad del solicitante y responde en el plazo que exija la ley aplicable. Cualquier rechazo o restricción se explicará junto con una vía de objeción. Los usuarios pueden solicitar una revisión humana de una decisión importante basada únicamente en un tratamiento automatizado.

6. Eliminación y seguridad
Cuando termina el plazo de conservación, la información electrónica se elimina de forma segura para que no pueda restaurarse razonablemente, y los registros en papel se trituran o incineran. Los registros conservados por ley se separan de los datos activos del servicio. La Empresa aplica control de acceso, cifrado en tránsito, protección de credenciales, registros y medidas de privilegio mínimo adecuadas al riesgo.

7. Cookies y analítica
El sitio web y las apps pueden usar almacenamiento estrictamente necesario y servicios de Firebase para el inicio de sesión, las preferencias, la analítica, los informes de fallos y la mensajería. Las tecnologías de analítica o publicidad no esenciales se presentarán con los controles adecuados a cada región cuando sea obligatorio. La app de Android usa el SDK de Meta y el sitio web usa el Píxel de Meta para medir las instalaciones y conversiones de los anuncios de la Empresa. Al abrir la app o visitar la web, el identificador de publicidad, los eventos de instalación, apertura, registro y compra, las páginas visitadas y las compras de créditos completadas, y la información del dispositivo y del navegador se envían automáticamente a Meta Platforms, Inc. (Estados Unidos e instalaciones globales), que puede usarlos para medir y optimizar la entrega de anuncios (política de privacidad de Meta: https://www.facebook.com/privacy/policy/). El contenido de las conversaciones, el audio y las imágenes nunca se envían a Meta. Puedes rechazarlo o limitarlo eliminando o restableciendo tu ID de publicidad en Ajustes > Google > Anuncios de tu teléfono y bloqueando cookies o activando la protección contra el rastreo en tu navegador. La app de iOS no usa el SDK de Meta. La Empresa no vende datos personales a cambio de dinero.

8. Menores
El Servicio no está dirigido a menores de 16 años. Si la Empresa descubre que un menor no apto creó una cuenta, la restringirá y eliminará, sin perjuicio de las obligaciones legales de conservación.

9. Contacto y reclamaciones
- Responsable de privacidad: {settings.privacy_officer_name}
- Correo electrónico: {settings.privacy_officer_email}
- Atención al cliente: {settings.legal_support_email}
Los usuarios también pueden acudir a la autoridad competente en materia de privacidad o de consumo de su lugar de residencia.

10. Cambios e idioma
Los cambios importantes se anuncian antes de entrar en vigor. Esta versión en español se ofrece por accesibilidad; si contradice la versión en coreano, prevalece la versión en coreano en la medida permitida por la legislación local obligatoria.

Fecha de entrada en vigor: {effective}"""

    privacy_consent = f"""Consentimiento para la recopilación y el uso de datos personales (obligatorio)

Responsable: {settings.legal_company_name}

Datos: proveedor e identificador del inicio de sesión social, correo facilitado por el proveedor, apodo, fecha de nacimiento, información de perfil opcional, texto e imágenes enviados, audio del micrófono, transcripción, resultados de la IA, registros de personajes, conversaciones y llamadas, datos de interacción y progresión, registros del dispositivo y de seguridad.

Finalidades: creación de la cuenta y autenticación, verificación de la edad mínima, conversación con IA, transcripción, selección de contenido, continuidad y progresión, atención al cliente, seguridad y prevención de abusos.

Conservación: hasta la eliminación de la cuenta, salvo que la Empresa descarta el audio original del micrófono después de la transcripción y que los registros sujetos a un plazo legal de conservación se aíslan y conservan durante ese plazo.

Puedes negarte a dar este consentimiento, pero la Empresa no puede crear ni operar tu cuenta sin los datos necesarios para el Servicio principal. Las opciones de género y de marketing no afectan al uso del Servicio principal.

Contacto: {settings.privacy_officer_email}"""

    marketing = f"""Consentimiento para recibir notificaciones push promocionales (opcional)

Remitente: {settings.legal_company_name}
Canal: notificaciones push de la app
Finalidad y contenido: beneficios, promociones, nuevos personajes, eventos y ofertas de servicios de pago
Conservación: hasta que retires el consentimiento o elimines la cuenta

Puedes rechazar o retirar más tarde este consentimiento opcional en Configuración sin perder el Servicio principal. Los avisos transaccionales, de seguridad y los exigidos por la ley pueden enviarse igualmente, independientemente de esta elección de marketing. Los avisos promocionales enviados entre las 21:00 y las 8:00, hora local, requieren el consentimiento por separado que exija la ley aplicable.

Contacto: {settings.legal_support_email}"""


    payment_terms = f"""Términos del servicio de pago

1. El producto, el precio, la moneda, los créditos de pago y de bono, las condiciones de cancelación y el vencimiento se muestran antes de confirmar. Los créditos de pago vencen un año después de la fecha de pago.
2. Los datos de la tarjeta y de otros medios de pago se introducen directamente en la interfaz de la tienda de aplicaciones o del proveedor de pagos, y la Empresa no los almacena. La Empresa verifica con el proveedor el estado del pago, el importe y la moneda antes de otorgar los créditos.
3. Los créditos de pago no usados pueden reembolsarse por completo. En los reembolsos por uso parcial se descuenta la parte usada cuando la ley lo permita. Los reembolsos se realizan únicamente al medio de pago original, no en efectivo ni por transferencia bancaria. Los reembolsos revierten los créditos de bono asociados. Las compras en tiendas de aplicaciones también siguen el proceso de reembolso de la tienda.
4. Los tipos de cambio mostrados como referencia no son el importe cobrado. Prevalecen la moneda y el importe que se muestran inmediatamente antes de confirmar el pago.
5. Las consultas sobre pagos y las solicitudes de reembolso pueden enviarse a {settings.legal_support_email}.

Información de la empresa
{seller}

Fecha de entrada en vigor: {effective}"""

    payment_privacy = f"""Consentimiento para la recopilación y el uso de datos de pago (obligatorio)

Responsable: {settings.legal_company_name}
Datos: identificador de miembro, producto, importe, moneda, número de pedido, identificador de transacción del proveedor, descripción enmascarada del medio de pago, estado y fechas de aprobación, cancelación y reembolso, y registro de créditos. El país de acceso se usa solo para elegir el medio de pago (tarjeta coreana o PayPal fuera de Corea) y la moneda, y no se almacena.
Finalidades: pago, recibo, otorgamiento de créditos, cancelación, reembolso, contabilidad, prevención del fraude y gestión de disputas.
Conservación: los registros de transacciones, pagos y suministro, cinco años, y los registros de reclamaciones o disputas de consumo, tres años, cuando se aplique la ley coreana; solo más tiempo cuando otra ley aplicable lo exija.

Puedes negarte, pero los servicios de pago no pueden prestarse sin los datos necesarios para procesar y acreditar la transacción. Las funciones gratuitas siguen disponibles.

Contacto: {settings.privacy_officer_email}"""

    payment_third_party = f"""Consentimiento para compartir datos de pago (obligatorio)

Destinatarios: PortOne Co., Ltd. como pasarela de pago; KG Inicis para pagos con tarjeta al acceder desde Corea; y PayPal para pagos al acceder desde fuera de Corea.

Transferencia fuera de Corea: cuando pagas con PayPal desde fuera de Corea, los datos siguientes se transmiten por la red, a través de PortOne, a las instalaciones de procesamiento de PayPal fuera de Corea (incluidos los Estados Unidos) en el momento del pago, con las finalidades y la conservación que se indican abajo. Si no quieres esta transferencia, no uses el pago desde el extranjero; en ese caso, las compras de pago no estarán disponibles fuera de Corea.

Datos: número de pedido, producto, importe, moneda, nombre del pagador, correo electrónico, número de teléfono e información de la transacción que exija el proveedor elegido.

Finalidades: autorización, cancelación, liquidación, recibo, prevención del fraude y gestión de disputas.

Conservación: durante el período que la normativa financiera y de consumo exija a cada destinatario y según su política de privacidad publicada.

Puedes negarte, pero la transacción de pago elegida no podrá procesarse. La pantalla de pago identifica al proveedor real antes de enviar los datos."""

    identity = f"""Consentimiento para la recopilación y el uso de datos para la verificación de identidad (obligatorio para funciones restringidas)

La verificación de identidad se realiza en la interfaz segura del proveedor a través de PortOne y NHN KCP para el canal actual de teléfonos móviles coreanos. El proveedor y el operador obtienen directamente el nombre y los datos del teléfono; la Empresa solo recibe el resultado de la verificación y los datos que se indican abajo.

Datos que recibe la Empresa: información de vinculación (CI), fecha de nacimiento, género, condición de nacionalidad, operador, hora y resultado de la verificación. A través de este resultado, la Empresa no recibe ni almacena el número de registro de residente, el nombre ni el número de teléfono.

Finalidades: verificación de la identidad y de la mayoría de edad, comprobación de cuentas duplicadas, prevención del fraude y cumplimiento de la ley.

Conservación: hasta la eliminación de la cuenta, salvo que se aplique una obligación legal de conservación. Una verificación posterior sustituye el resultado vigente.

Puedes negarte. Las funciones principales que no requieren verificación de identidad siguen disponibles, pero no podrán ofrecerse el contenido con restricción de edad ni otras funciones que legalmente requieran verificación.

Contacto: {settings.privacy_officer_email}"""

    common = {"locale": "es-ES", "jurisdiction": "GLOBAL"}
    return (
        LegalDocument(
            "terms_of_service", 5, "Términos del servicio", terms, True, consent_version=5, **common
        ),
        LegalDocument(
            "privacy_policy", 5, "Política de privacidad", privacy, False, consent_version=5, **common
        ),
        LegalDocument(
            "privacy_consent",
            2,
            "Consentimiento para la recopilación y el uso de datos personales",
            privacy_consent,
            True,
            consent_version=5,
            **common,
        ),
        LegalDocument(
            "marketing",
            2,
            "Consentimiento para notificaciones push promocionales",
            marketing,
            False,
            **common,
        ),
        LegalDocument("payment_terms", 6, "Términos del servicio de pago", payment_terms, False, consent_version=3, **common),
        LegalDocument(
            "payment_privacy_consent",
            4,
            "Consentimiento para la recopilación y el uso de datos de pago",
            payment_privacy,
            False,
            **common,
        ),
        LegalDocument(
            "payment_third_party",
            3,
            "Consentimiento para compartir datos de pago",
            payment_third_party,
            False,
            **common,
        ),
        LegalDocument(
            "identity_privacy_consent",
            2,
            "Consentimiento para la recopilación y el uso de datos para la verificación de identidad",
            identity,
            False,
            **common,
        ),
    )

