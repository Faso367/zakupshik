import { describe, expect, it, vi } from 'vitest'
import { readApiError } from '../../app/api/client'
import {
  candidateBody, communityCategoryKey, communityFields, createCommunitySubmission,
} from '../../app/utils/communityForms'

describe('ключ записи комментария и кандидата', () => {
  it('повтор после обрыва использует тот же ключ, а самостоятельная отправка того же текста получает новый', async () => {
    const newKey = vi.fn().mockReturnValueOnce('first').mockReturnValueOnce('second')
    const send = createCommunitySubmission(newKey)
    const write = vi.fn<(key: string) => Promise<string>>()
      .mockRejectedValueOnce(new TypeError('Network error'))
      .mockResolvedValue('saved')
    const body = { text: 'Уточнить минимальную партию.' }

    await expect(send('1:supplier-a', body, write)).rejects.toThrow('Network error')
    await expect(send('1:supplier-a', body, write)).resolves.toBe('saved')
    await expect(send('1:supplier-a', body, write)).resolves.toBe('saved')
    expect(write.mock.calls).toEqual([['first'], ['first'], ['second']])
  })

  it('изменение черновика или сеанса и конфликт ключа требуют своего ключа', async () => {
    const newKey = vi.fn().mockReturnValueOnce('a').mockReturnValueOnce('b')
      .mockReturnValueOnce('c').mockReturnValueOnce('d')
    const send = createCommunitySubmission(newKey)
    const failure = new TypeError('Network error')
    const conflict = { status: 409, code: 'idempotency_key_conflict', fields: [], message: 'Ключ уже использован.' }
    const write = vi.fn<(key: string) => Promise<string>>()
      .mockRejectedValueOnce(failure).mockRejectedValueOnce(failure)
      .mockRejectedValueOnce(conflict).mockResolvedValueOnce('saved')
    const current = { name: 'Поставщик Б', category_id: 'flour' }

    await expect(send('1', { ...current, name: 'Поставщик А' }, write)).rejects.toBe(failure)
    await expect(send('1', current, write)).rejects.toBe(failure)
    await expect(send('2', current, write)).rejects.toBe(conflict)
    await expect(send('2', current, write)).resolves.toBe('saved')
    expect(write.mock.calls).toEqual([['a'], ['b'], ['c'], ['d']])
  })
})

describe('связь поля с ошибкой', () => {
  it('соединяет aria-describedby текста с ID ошибки из ответа 422', () => {
    const failure = readApiError(new Response(null, { status: 422 }), {
      error: {
        code: 'validation_error', message: 'Введите текст комментария.',
        fields: [{ field: 'text', code: 'required' }],
      },
    })
    const fields = communityFields('comments', failure)

    expect(fields.attributes('text')).toEqual({
      id: 'comments-text',
      'aria-invalid': 'true',
      'aria-describedby': fields.errorId('text'),
    })
    expect(fields.message('text')).toBe('Введите текст комментария.')
    expect(fields.attributes('name')['aria-invalid']).toBeUndefined()
    expect(communityFields('other-card', failure).errorId('text')).not.toBe(fields.errorId('text'))
  })

  it('прикрепляет ошибку порога к числу и ошибку территории к выбору зоны', () => {
    const number = communityFields('candidate', {
      status: 422, code: 'validation_error', message: 'Неверный порог.', fields: [{ field: 'value', code: 'invalid' }],
    }, { value: 'free_value' })
    expect(number.attributes('free_value')['aria-describedby']).toBe(number.errorId('free_value'))
    expect(number.attributes('free_unit')['aria-describedby']).toBeUndefined()

    const territory = communityFields('candidate', {
      status: 422, code: 'validation_error', message: 'Территория доставки не найдена.',
      fields: [{ field: 'territory_codes', code: 'unknown_territory' }],
    })
    expect(territory.attributes('territory_codes')['aria-describedby']).toBe(territory.errorId('territory_codes'))
    expect(territory.attributes('category_id')['aria-invalid']).toBeUndefined()
  })
})

describe('форма кандидата и категория', () => {
  function form(values: Record<string, string>) {
    const result = new FormData()
    for (const [field, value] of Object.entries(values)) result.set(field, value)
    return result
  }

  it('отправляет кандидата без условий, если заполнены только обязательные поля', () => {
    expect(candidateBody(form({ name: '  Поставщик Б  ', category_id: 'flour' })))
      .toEqual({ name: 'Поставщик Б', category_id: 'flour' })
  })

  it('передаёт код территории, единицу порога и явное отсутствие самовывоза', () => {
    const body = candidateBody(form({
      name: 'Поставщик Б', category_id: 'flour', territory_codes: 'ekaterinburg',
      free_value: '4500', free_unit: 'RUB', qualification: 'В пределах города',
      pickup_available: 'no', pickup_info: 'Прежний текст', contact: 'office@example.invalid',
    }))
    expect(body.contact).toEqual({ kind: 'email', value: 'office@example.invalid' })
    expect(body.delivery).toEqual({
      territory_codes: ['ekaterinburg'], pickup_available: false,
      free_delivery_from: { value: '4500', unit: 'RUB', qualification: 'В пределах города' },
    })
  })

  it('связывает ошибку источника с его полем и распознаёт повтор вводимого названия категории', () => {
    expect(() => candidateBody(form({
      name: 'Поставщик Б', category_id: 'flour', source_url: 'mailto:office@example.invalid',
    }))).toThrow(expect.objectContaining({ fields: [{ field: 'source_url', code: 'validation_error' }] }))
    expect(communityCategoryKey('  ХЛЕБНАЯ   МУКА ')).toBe(communityCategoryKey('Хлебная мука'))
  })
})
