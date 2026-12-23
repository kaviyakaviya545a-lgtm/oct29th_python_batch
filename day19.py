# print('secure connection has been established to bank server')
# try:
#     p=int(input('enter your principal'))
#     t=int(input('enter the duration:'))
#     r=10
#     si=(p*t*r)/100
#     print('simple interest=',si)
# except:
#     print('please provide a numerical value')
# print('secure connection has been closed to the bank server')    


class accountholder:
    def __init__(self):
     self.bal=10000
ah=accountholder()
print(ah.bal)
ah.bal=-20000
print(ah.bal)
    